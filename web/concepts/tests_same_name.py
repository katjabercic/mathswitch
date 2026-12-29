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

    def test_same_name_without_relationship_is_still_one_concept(self):
        self.compute()
        self.assertEqual(self.concept_of(self.motion), self.concept_of(self.series))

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

    def test_recompute_separates_merged_items_and_is_stable(self):
        self.compute()
        self.mark_different(self.motion, self.series)
        call_command("compute_concepts")
        first = (self.concept_of(self.motion), self.concept_of(self.series))
        self.assertNotEqual(*first)
        call_command("compute_concepts")
        self.assertEqual(
            first, (self.concept_of(self.motion), self.concept_of(self.series))
        )
        self.assertEqual(Concept.objects.count(), 2)
