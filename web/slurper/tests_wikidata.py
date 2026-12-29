from unittest.mock import Mock, patch

from concepts.models import Item, Link
from django.core.management import CommandError, call_command
from django.test import TestCase

WD = "http://www.wikidata.org/entity/"


class WikidataSlurperTest(TestCase):
    def setUp(self):
        # Imported here because the module queries the database when loaded.
        from slurper import source_wikidata

        self.module = source_wikidata
        self.slurper = source_wikidata.WikidataSlurper(
            Item.Source.WIKIDATA, "\n  ?item wdt:P2579 wd:Q395 .\n"
        )
        self.slurper.page_size = 2
        patcher = patch.object(source_wikidata.time, "sleep")
        patcher.start()
        self.addCleanup(patcher.stop)

    def fetch(self, *responses):
        with patch.object(
            self.module, "run_sparql_query", side_effect=responses
        ) as mock_query:
            pages = list(self.slurper.fetch_pages())
        return pages, [call.args[0] for call in mock_query.call_args_list]

    @staticmethod
    def rows(*identifiers):
        return [{"item": {"value": WD + identifier}} for identifier in identifiers]

    def test_finds_ids_first_then_loads_details_in_batches(self):
        pages, queries = self.fetch(
            self.rows("Q10", "Q9", "Q9", "Q2"), self.rows("Q2", "Q9"), self.rows("Q10")
        )
        self.assertEqual(pages, [self.rows("Q2", "Q9"), self.rows("Q10")])
        ids_query, first, second = queries
        self.assertIn("?item wdt:P2579 wd:Q395 .", ids_query)
        self.assertNotIn("GROUP BY", ids_query)
        self.assertIn("VALUES ?item { wd:Q2 wd:Q9 }", first)
        self.assertIn("VALUES ?item { wd:Q10 }", second)

    def test_numbers_and_humans_are_excluded(self):
        query = self.slurper.build_ids_query()
        for excluded in ("wd:Q21199", "wd:Q28920044", "wd:Q16317911", "wd:Q5 "):
            self.assertIn(excluded, query)

    def test_failed_batch_is_reported_and_the_rest_still_loads(self):
        with self.assertLogs(level="ERROR") as logs:
            pages, _ = self.fetch(self.rows("Q1", "Q2", "Q3"), None, self.rows("Q3"))
        self.assertEqual(pages, [self.rows("Q3")])
        self.assertIn("could not load 2 items (Q1 to Q2)", logs.output[0])

    def test_stops_when_wikidata_is_down(self):
        self.slurper.page_size = 1
        with self.assertLogs(level="ERROR"):
            _, queries = self.fetch(
                self.rows("Q1", "Q2", "Q3", "Q4", "Q5"), None, None, None
            )
        self.assertEqual(len(queries), 4)

    def test_failed_id_query_is_reported(self):
        with self.assertLogs(level="ERROR"):
            pages, queries = self.fetch(None)
        self.assertEqual((pages, len(queries)), ([], 1))

    def test_no_matching_items_sends_no_details_query(self):
        pages, queries = self.fetch([])
        self.assertEqual((pages, len(queries)), ([], 1))

    def test_command_limits_items_per_query(self):
        with (
            patch.object(self.module, "SLURPERS", [self.slurper]),
            patch.object(self.module, "run_sparql_query") as mock_query,
            patch.object(self.module, "WD_RELATIONSHIP_SLURPER"),
        ):
            mock_query.side_effect = lambda query, label: (
                self.rows("Q1") if "GROUP BY" in query else self.rows("Q3", "Q1")
            )
            call_command("import_wikidata", "--limit=1")
        details = [c.args[0] for c in mock_query.call_args_list if "GROUP" in c.args[0]]
        self.assertEqual(len(details), 2)  # once for items, once for links
        for query in details:
            self.assertIn("VALUES ?item { wd:Q1 }", query)
        self.assertEqual(Item.objects.get().identifier, "Q1")

    def test_links_only_links_other_sources_to_wikidata_without_new_items(self):
        for source, identifier in (("Wd", "Q1"), ("nL", "ring"), ("WpEN", "Ring")):
            Item.objects.create(
                source=source, identifier=identifier, url=WD, name="ring"
            )
        row = {
            "item": {"value": WD + "Q1"},
            "nlabID": {"value": "ring"},
            "wp_en": {"value": "https://en.wikipedia.org/wiki/Ring"},
        }
        unknown = {"item": {"value": WD + "Q2"}, "nlabID": {"value": "group"}}
        slurper = self.module.WikidataSlurper(Item.Source.NLAB, "")
        with (
            patch.object(self.module, "SLURPERS", [slurper]),
            patch.object(slurper, "fetch_all", return_value=[row, unknown]),
        ):
            call_command("import_wikidata", "--links-only")
        self.assertEqual(
            set(Link.objects.values_list("source__source", "destination__source")),
            {("nL", "Wd"), ("nL", "WpEN")},
        )
        self.assertEqual(Item.objects.count(), 3)

    def test_command_rejects_non_positive_limit(self):
        with self.assertRaises(CommandError):
            call_command("import_wikidata", "--limit=0")


class SparqlServiceTest(TestCase):
    @patch("slurper.wikidata_service.time.sleep")
    @patch("slurper.wikidata_service.requests.post")
    def test_retries_then_returns_rows_or_none(self, mock_post, mock_sleep):
        from slurper.wikidata_service import run_sparql_query

        ok = Mock(status_code=200)
        ok.json.return_value = {"results": {"bindings": []}}
        mock_post.side_effect = [Mock(status_code=500), ok]
        self.assertEqual(run_sparql_query("q", "test"), [])
        mock_post.side_effect = [Mock(status_code=500)] * 5
        with self.assertLogs(level="ERROR"):
            self.assertIsNone(run_sparql_query("q", "test"))
