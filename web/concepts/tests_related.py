from concepts.models import Concept, Item, ItemRelationship, Relationship
from django.test import TestCase


class RelatedConceptsTest(TestCase):
    def setUp(self):
        self.ring = self.item("Q1", "ring")
        self.theory = self.item("Q2", "ring theory")
        self.ideal = self.item("Q3", "ideal")
        self.string_theory = self.item("Q4", "string theory")
        self.brane = self.item("Q5", "brane")
        self.physics = self.item("Q6", "gauge", domain=Item.Domain.PHYSICS)
        self.reference = Item.objects.create(
            source=Item.Source.WIKIDATA,
            identifier="Q9",
            url="https://example.com/Q9",
            name="hidden target",
            is_reference=True,
        )
        for item in (self.ring, self.ideal, self.physics):
            self.relate(item, "P2579", "studied by", self.theory)
        self.relate(self.theory, "P2578", "is the study of", self.ring)
        self.relate(self.brane, "P2579", "studied by", self.string_theory)
        self.relate(self.ring, "P31", "instance of", self.reference)
        self.relate(self.ring, "P31", "instance of", self.ring)

    def item(self, identifier, name, domain=Item.Domain.MATHEMATICS):
        item = Item(
            source=Item.Source.WIKIDATA,
            identifier=identifier,
            url="https://example.com/" + identifier,
            name=name,
            domain=domain,
        )
        item.concept = item.to_concept()
        item.concept.save()
        item.save()
        return item

    def relate(self, source, identifier, name, target):
        relationship, _ = Relationship.objects.get_or_create(
            source=Item.Source.WIKIDATA,
            identifier=identifier,
            defaults={"name": name, "url": "https://example.com/" + identifier},
        )
        ItemRelationship.objects.create(
            source_item=source, relationship=relationship, target_item=target
        )

    def related(self, url):
        return {
            group["name"]: [c["normal_name"] for c in group["concepts"]]
            for group in self.client.get(url).context["related"]
        }

    def test_concept_page_merges_both_directions_without_duplicates(self):
        self.assertEqual(
            self.related("/concept/ring-theory/"), {"studies": ["ideal", "ring"]}
        )
        self.assertEqual(
            self.related("/concept/ring/"), {"studied by": ["ring-theory"]}
        )

    def test_search_for_ring_finds_what_ring_theory_studies(self):
        related = self.related("/results/ring")
        self.assertEqual(related["studied by ring theory"], ["ideal", "ring"])
        # "string theory" contains "ring", but is not about rings
        self.assertNotIn("studied by string theory", related)
        self.assertContains(self.client.get("/results/ring"), 'href="/concept/ideal"')

    def test_hidden_items_are_not_shown(self):
        for url in ("/concept/ring/", "/results/ring", "/concept/ring-theory/"):
            response = self.client.get(url)
            self.assertNotContains(response, "hidden target")
            self.assertNotContains(response, "gauge")

    def test_page_without_relationships_has_no_related_section(self):
        Concept.objects.create(name="lonely", normal_name="lonely")
        for url in ("/concept/lonely/", "/results/lonely", "/results/!"):
            self.assertNotContains(self.client.get(url), "Related concepts")
