from unittest.mock import patch

from concepts.models import Concept, Item
from concepts.views import SOURCE_SITES
from django.test import TestCase


@patch("concepts.views.PAGE_SIZE", 2)
class SourceEntriesTest(TestCase):
    def setUp(self):
        for name in ("ring", "group", "field"):
            self.item(name, Item.Source.NLAB)
        self.item("lattice", Item.Source.WIKIDATA)

    def item(self, name, source, with_concept=True, **kwargs):
        item = Item(
            source=source,
            identifier=name,
            url=f"https://example.com/{source}/{name}",
            name=name,
            **kwargs,
        )
        if with_concept:
            item.concept = item.to_concept()
            item.concept.save()
        item.save()

    def names(self, url):
        response = self.client.get(url)
        return [entry["display_name"] for entry in response.context["entries"]]

    def test_homepage_links_each_source_to_entries_and_website(self):
        response = self.client.get("/")
        self.assertEqual(set(SOURCE_SITES), set(Item.Source))
        for source, (_, url) in SOURCE_SITES.items():
            self.assertContains(response, f'href="/search/?source={source.value}"')
            self.assertContains(response, f'href="{url}"')
        self.assertContains(response, "(3 entries,")

    def test_entries_are_filtered_by_source_and_paged(self):
        self.assertEqual(self.names("/search/?source=nL"), ["field", "group"])
        self.assertEqual(self.names("/search/?source=nL&page=2"), ["ring"])
        response = self.client.get("/search/?source=nL")
        self.assertContains(response, "?source=nL&amp;page=2")
        self.assertContains(response, 'href="/concept/field"')
        self.assertContains(response, 'href="https://example.com/nL/field"')

    def test_invalid_page_shows_an_existing_page(self):
        self.assertEqual(self.names("/search/?source=nL&page=abc"), ["field", "group"])
        self.assertEqual(self.names("/search/?source=nL&page=99"), ["ring"])

    def test_unknown_source_is_not_found(self):
        self.assertEqual(self.client.get("/search/?source=nope").status_code, 404)

    def test_hidden_and_out_of_scope_entries_are_left_out(self):
        self.item("hidden", Item.Source.WIKIDATA, False, is_reference=True)
        self.item("quark", Item.Source.WIKIDATA, domain=Item.Domain.PHYSICS)
        self.assertEqual(self.names("/search/?source=Wd"), ["lattice"])

    def test_entry_without_concept_links_only_to_the_original(self):
        self.item("orphan", Item.Source.OEIS, False)
        response = self.client.get("/search/?source=OEIS")
        self.assertContains(response, "https://example.com/OEIS/orphan")
        self.assertNotContains(response, "/concept/orphan")

    def test_search_by_name_still_opens_the_concept(self):
        for url in ("/search/?q=ring", "/search/?q=ring&source="):
            self.assertRedirects(
                self.client.get(url),
                "/concept/ring?q=ring",
                fetch_redirect_response=False,
            )

    def test_search_results_are_paged(self):
        for i in range(3):
            Concept.objects.create(name=f"knot {i}", normal_name=f"knot-{i}")
        first = self.client.get("/results/knot")
        self.assertEqual(len(first.context["results"]), 2)
        self.assertContains(first, "?page=2")
        second = self.client.get("/results/knot?page=2")
        self.assertEqual(
            [r["normal_name"] for r in second.context["results"]], ["knot-2"]
        )
