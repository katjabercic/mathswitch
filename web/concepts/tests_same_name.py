from concepts.models import Concept, Item, ItemRelationship, Link, Relationship
from django.core.management import call_command
from django.test import TestCase


class SameNameConceptsTest(TestCase):
    def setUp(self):
        self.different_from = Relationship.objects.create(
            source=Item.Source.WIKIDATA,
            identifier=Relationship.WD_DIFFERENT_FROM,
            url="http://www.wikidata.org/entity/P1889",
            name="different from",
        )
        self.motion = self.item("Q1", "acceleration", description="of a body")
        self.series = self.item("Q2", "acceleration", description="of a series")

    def item(self, identifier, name, source=Item.Source.WIKIDATA, **kwargs):
        return Item.objects.create(
            source=source,
            identifier=identifier,
            url="https://example.com/" + identifier,
            name=name,
            **kwargs,
        )

    def mark_different(self, source, target):
        ItemRelationship.objects.create(
            source_item=source, relationship=self.different_from, target_item=target
        )

    def compute(self):
        call_command("link_same")
        call_command("compute_concepts")

    def concept_of(self, item):
        item.refresh_from_db()
        return item.concept

    def test_wikidata_items_with_one_name_stay_apart_without_relationship(self):
        self.compute()
        self.assertEqual(self.concept_of(self.motion).normal_name, "acceleration")
        self.assertEqual(self.concept_of(self.series).normal_name, "acceleration-q2")
        self.assertEqual(self.concept_of(self.series).description, "of a series")

    def test_ambiguous_entries_do_not_join_a_wikidata_item(self):
        nlab = self.item("acceleration", "Acceleration", source=Item.Source.NLAB)
        agda = self.item("acc", "acceleration", source=Item.Source.AGDA_UNIMATH)
        self.compute()
        concept = self.concept_of(nlab)
        self.assertEqual(concept, self.concept_of(agda))
        self.assertEqual(concept.normal_name, "acceleration-nl")
        self.assertEqual(Concept.objects.count(), 3)

    def test_entry_joins_the_only_wikidata_item_with_its_name(self):
        ring = self.item("Q5", "ring")
        nlab = self.item("ring", "Ring", source=Item.Source.NLAB)
        self.compute()
        self.assertEqual(self.concept_of(ring), self.concept_of(nlab))

    def test_link_stated_by_a_source_still_joins_wikidata_items(self):
        nlab = self.item("acceleration", "Acceleration", source=Item.Source.NLAB)
        for item in (self.motion, self.series):
            Link.save_new(item, nlab, Link.Label.WIKIDATA)
        self.compute()
        self.assertEqual(self.concept_of(self.motion), self.concept_of(self.series))
        self.mark_different(self.motion, self.series)
        call_command("compute_concepts")
        self.assertNotEqual(self.concept_of(self.motion), self.concept_of(self.series))

    def test_concept_with_more_sources_gets_the_plain_url(self):
        article = self.item("Acc", "Acc_(series)", source=Item.Source.WIKIPEDIA_EN)
        Link.save_new(self.series, article, Link.Label.WIKIDATA)
        self.compute()
        self.assertEqual(self.concept_of(self.series).normal_name, "acceleration")
        self.assertEqual(self.concept_of(self.motion).normal_name, "acceleration-q1")

    def test_mathematics_gets_the_plain_url_before_physics(self):
        physics = self.item("Q3", "atom", domain=Item.Domain.PHYSICS)
        article = self.item("Atom", "Atom", source=Item.Source.WIKIPEDIA_EN)
        Link.save_new(physics, article, Link.Label.WIKIDATA)
        order_theory = self.item("Q4", "atom")
        self.compute()
        self.assertEqual(self.concept_of(order_theory).normal_name, "atom")
        self.assertEqual(self.concept_of(physics).normal_name, "atom-q3")

    def test_symbols_without_a_slug_are_separate_reachable_concepts(self):
        percent = self.item("Q7", "%")
        slash = self.item("Q8", "/")
        self.compute()
        self.assertEqual(self.concept_of(percent).normal_name, "q7")
        self.assertEqual(self.concept_of(slash).normal_name, "q8")
        self.assertEqual(self.client.get("/concept/q7/").status_code, 200)

    def test_pages_link_to_other_meanings(self):
        self.item("Q5", "acceleration theorem")
        self.item("acceleration", "Acceleration", source=Item.Source.NLAB)
        self.item("Q6", "Acceleration", domain=Item.Domain.PHYSICS)
        self.compute()
        response = self.client.get("/concept/acceleration/")
        self.assertEqual(
            [
                (m["normal_name"], m["description"])
                for m in response.context["other_meanings"]
            ],
            [("acceleration-nl", "from nLab"), ("acceleration-q2", "of a series")],
        )
        self.assertContains(response, 'href="/concept/acceleration-q2"')
        self.assertNotContains(
            self.client.get("/concept/acceleration-theorem/"), "Other meanings"
        )

    def test_different_items_get_separate_reachable_concepts(self):
        self.mark_different(self.series, self.motion)
        self.compute()
        self.assertEqual(self.concept_of(self.motion).normal_name, "acceleration")
        self.assertEqual(self.concept_of(self.series).normal_name, "acceleration-q2")
        for item in (self.motion, self.series):
            response = self.client.get(f"/concept/Wd/{item.identifier}", follow=True)
            self.assertContains(response, item.description)
            self.assertContains(response, item.url + '"')
        results = self.client.get("/results/acceleration")
        self.assertContains(results, "of a body")
        self.assertContains(results, "of a series")
        self.assertEqual(self.client.get("/").context["concepts"], ["acceleration"])

    def test_shared_same_name_item_does_not_join_them(self):
        nlab = self.item("acceleration", "Acceleration", source=Item.Source.NLAB)
        Link.save_new(self.series, nlab, Link.Label.WIKIDATA)
        self.mark_different(self.motion, self.series)
        self.compute()
        self.assertNotEqual(self.concept_of(self.motion), self.concept_of(self.series))
        # the link stated by Wikidata wins over the equal names
        self.assertEqual(self.concept_of(nlab), self.concept_of(self.series))

    def test_unlinked_items_with_clashing_slugs_stay_apart(self):
        hyphen = self.item("Q3", "Gibbs-Helmholtz")
        space = self.item("Q4", "Gibbs Helmholtz")
        self.mark_different(hyphen, space)
        self.compute()
        self.assertNotEqual(self.concept_of(hyphen), self.concept_of(space))

    def test_recompute_replaces_old_concepts_and_is_stable(self):
        stale = Concept.objects.create(
            name="acceleration", normal_name="acceleration", description="stale"
        )
        Concept.objects.create(name="gone", normal_name="gone")
        Item.objects.update(concept=stale)
        self.compute()
        expected = [("acceleration", "of a body"), ("acceleration-q2", "of a series")]
        for _ in range(2):
            self.assertEqual(
                sorted(Concept.objects.values_list("normal_name", "description")),
                expected,
            )
            call_command("compute_concepts")
