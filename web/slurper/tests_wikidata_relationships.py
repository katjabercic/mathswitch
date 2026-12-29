from unittest.mock import patch

from concepts.models import Concept, Item, ItemRelationship, Link, Relationship
from django.core.management import CommandError, call_command
from django.test import TestCase, TransactionTestCase
from slurper.source_wikidata_relationships import WD_RELATIONSHIP_SLURPER

WD = "http://www.wikidata.org/entity/"
RUN_QUERY = "slurper.source_wikidata_relationships.run_sparql_query"


def make_item(identifier, name, source=Item.Source.WIKIDATA, **kwargs):
    return Item.objects.create(
        source=source,
        identifier=identifier,
        url=WD + identifier,
        name=name,
        **kwargs,
    )


def row(item, prop, target, label=None):
    return {
        "item": {"value": WD + item},
        "property": {"value": WD + prop},
        "target": {"value": WD + target},
        "targetLabel": {"value": label or target},
    }


class NoSleepMixin:
    def setUp(self):
        super().setUp()
        patcher = patch("slurper.source_wikidata_relationships.time.sleep")
        patcher.start()
        self.addCleanup(patcher.stop)


class RelationshipSlurperTest(NoSleepMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.ring = make_item("Q1", "ring")
        self.theory = make_item("Q2", "ring theory")

    def triples(self):
        return set(
            ItemRelationship.objects.values_list(
                "source_item__identifier",
                "relationship__identifier",
                "target_item__identifier",
            )
        )

    @patch(RUN_QUERY)
    def test_links_existing_target_without_changing_it(self, mock_query):
        mock_query.return_value = [row("Q1", "P2579", "Q2", "other label")]
        WD_RELATIONSHIP_SLURPER.save_relationships([self.ring])
        self.assertEqual(self.triples(), {("Q1", "P2579", "Q2")})
        self.theory.refresh_from_db()
        self.assertEqual(self.theory.name, "ring theory")
        self.assertFalse(self.theory.is_reference)
        self.assertEqual(Item.objects.count(), 2)

    @patch(RUN_QUERY)
    def test_unknown_target_becomes_one_shared_reference_item(self, mock_query):
        mock_query.return_value = [
            row("Q1", "P31", "Q9", "structure"),
            row("Q2", "P31", "Q9", "structure"),
            row("Q2", "P361", "Q8"),
        ]
        WD_RELATIONSHIP_SLURPER.save_relationships([self.ring, self.theory])
        structure = Item.objects.get(identifier="Q9")
        self.assertTrue(structure.is_reference)
        self.assertEqual(structure.name, "structure")
        self.assertEqual(structure.incoming_relationships.count(), 2)
        self.assertIsNone(Item.objects.get(identifier="Q8").name)

    @patch(RUN_QUERY)
    def test_rerun_adds_only_missing_relationships(self, mock_query):
        mock_query.return_value = [row("Q1", "P2579", "Q2")]
        WD_RELATIONSHIP_SLURPER.save_relationships([self.ring])
        mock_query.return_value = [
            row("Q1", "P2579", "Q2"),
            row("Q1", "P31", "Q9"),
        ]
        self.assertEqual(WD_RELATIONSHIP_SLURPER.save_relationships([self.ring]), 1)
        self.assertEqual(len(self.triples()), 2)
        self.assertEqual(ItemRelationship.objects.count(), 2)
        self.assertEqual(Relationship.objects.filter(identifier="P31").count(), 1)

    @patch(RUN_QUERY)
    def test_failed_batch_stays_unsynced_and_later_batches_run(self, mock_query):
        mock_query.side_effect = [None, []]
        with self.assertLogs(level="ERROR"):
            WD_RELATIONSHIP_SLURPER.save_relationships(
                [self.ring, self.theory], batch_size=1
            )
        self.assertEqual(
            list(Item.objects.for_relationship_import()),
            [self.ring],
        )

    @patch(RUN_QUERY, return_value=None)
    def test_stops_when_wikidata_is_down(self, mock_query):
        items = [make_item(f"Q10{i}", f"item {i}") for i in range(6)]
        with self.assertLogs(level="ERROR"):
            WD_RELATIONSHIP_SLURPER.save_relationships(items, batch_size=1)
        self.assertEqual(mock_query.call_count, 3)


class RelationshipCommandTest(NoSleepMixin, TestCase):
    def setUp(self):
        super().setUp()
        for i in range(1, 13):
            make_item(f"Q{i}", f"item {i}")
        make_item("Q50", "force", domain=Item.Domain.PHYSICS)
        make_item("Q60", "placeholder", is_reference=True)
        make_item("ring", "ring", source=Item.Source.NLAB)

    def queried(self, *args):
        """Item identifiers sent to Wikidata, one list per query."""
        with patch(RUN_QUERY, return_value=[]) as mock_query:
            call_command("import_wikidata_relationships", *args, verbosity=0)
        return [
            [
                word.removeprefix("wd:")
                for word in call.args[0]
                .split("VALUES ?item {")[1]
                .split("}")[0]
                .split()
            ]
            for call in mock_query.call_args_list
        ]

    def test_queries_ten_wikidata_items_at_a_time(self):
        self.assertEqual([len(ids) for ids in self.queried("--batch-size=10")], [10, 3])
        self.assertEqual(self.queried(), [])

    def test_limit_continues_where_the_last_run_stopped(self):
        self.assertEqual(self.queried("--limit=2"), [["Q1", "Q2"]])
        self.assertEqual(self.queried("--limit=2"), [["Q3", "Q4"]])

    def test_filters_and_force(self):
        self.assertEqual(self.queried("--domain=phys"), [["Q50"]])
        self.assertEqual(self.queried("--item=Q50"), [["Q50"]])
        self.assertEqual(self.queried("--domain=phys"), [])
        self.assertEqual(self.queried("--domain=phys", "--force"), [["Q50"]])

    def test_rejects_non_positive_limit(self):
        with self.assertRaises(CommandError):
            self.queried("--limit=0")


class ReferenceItemVisibilityTest(TestCase):
    def test_reference_items_never_become_concepts_or_links(self):
        ring = make_item("Q1", "ring")
        nlab = make_item("ring", "Ring", source=Item.Source.NLAB)
        group = make_item("Q3", "group")
        reference = make_item("Q9", "ring", is_reference=True)
        relationship = Relationship.objects.create(
            source=Item.Source.WIKIDATA, identifier="P1889", url=WD, name="different"
        )
        for target in (group, reference):
            ItemRelationship.objects.create(
                source_item=ring, relationship=relationship, target_item=target
            )
        call_command("link_same")
        call_command("compute_concepts")
        for item in (ring, nlab, group, reference):
            item.refresh_from_db()
        self.assertEqual(Link.objects.count(), 1)
        self.assertEqual(ring.concept, nlab.concept)
        self.assertNotEqual(ring.concept, group.concept)
        self.assertIsNone(reference.concept)
        self.assertEqual(Concept.objects.count(), 2)

    def test_ui_ignores_reference_items(self):
        make_item("Q9", "branch of mathematics", is_reference=True)
        self.assertEqual(self.client.get("/concept/Wd/Q9").status_code, 404)
        response = self.client.get("/")
        counts = {s["id"]: s["count"] for s in response.context["sources"]}
        self.assertEqual(counts[Item.Source.WIKIDATA], 0)


class WikidataImportTest(NoSleepMixin, TransactionTestCase):
    def run_import(self, *identifiers, relationships=()):
        # Imported here because the module queries the database when loaded.
        from slurper.source_wikidata import WikidataSlurper

        slurper = WikidataSlurper(Item.Source.WIKIDATA, "")
        page = [
            {"item": {"value": WD + i}, "itemLabel": {"value": f"name {i}"}}
            for i in identifiers
        ]
        with (
            patch.object(slurper, "fetch_all", return_value=page),
            patch(RUN_QUERY, return_value=list(relationships)) as mock_query,
        ):
            slurper.save_items()
        return mock_query

    def test_import_loads_relationships_of_new_items_only(self):
        old = make_item("Q1", "my name")
        mock_query = self.run_import(
            "Q1", "Q2", relationships=[row("Q2", "P2579", "Q1")]
        )
        query = mock_query.call_args.args[0]
        self.assertIn("{ wd:Q2 }", query)
        old.refresh_from_db()
        self.assertEqual(old.name, "my name")
        self.assertEqual(ItemRelationship.objects.count(), 1)

    def test_import_without_new_items_sends_no_relationship_query(self):
        make_item("Q1", "ring")
        self.run_import("Q1").assert_not_called()

    def test_import_turns_reference_into_real_item_and_keeps_relationships(self):
        self.run_import("Q1", relationships=[row("Q1", "P2579", "Q2")])
        reference = Item.objects.get(identifier="Q2")
        self.assertTrue(reference.is_reference)
        self.run_import("Q2")
        item = Item.objects.get(identifier="Q2")
        self.assertEqual(item.pk, reference.pk)
        self.assertFalse(item.is_reference)
        self.assertEqual(item.name, "name Q2")
        self.assertEqual(item.incoming_relationships.count(), 1)

    def test_failed_relationship_query_keeps_imported_items(self):
        from slurper.source_wikidata import WikidataSlurper

        slurper = WikidataSlurper(Item.Source.WIKIDATA, "")
        page = [{"item": {"value": WD + "Q1"}, "itemLabel": {"value": "ring"}}]
        with (
            patch.object(slurper, "fetch_all", return_value=page),
            patch(RUN_QUERY, return_value=None),
            self.assertLogs(level="ERROR"),
        ):
            slurper.save_items()
        self.assertEqual(Item.objects.for_relationship_import().count(), 1)
