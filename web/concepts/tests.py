from unittest import skipIf, skipUnless

from concepts.models import Concept
from concepts.utils import normalize_concept_name
from django.db import connection
from django.test import TestCase

IS_POSTGRES = connection.vendor == "postgresql"


class ConceptSearchTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        for name in ["Möbius strip", "Klein bottle", "Hilbert space"]:
            Concept.objects.create(name=name, normal_name=normalize_concept_name(name))

    def names(self, query):
        return [c.normal_name for c in Concept.objects.search(query)]

    def test_substring_match(self):
        self.assertEqual(self.names("bottle"), ["klein-bottle"])

    def test_umlaut_digraph_match(self):
        self.assertEqual(self.names("Moebius"), ["mobius-strip"])

    @skipIf(IS_POSTGRES, "substring fallback is for non-Postgres backends")
    def test_typo_not_matched_without_postgres(self):
        self.assertEqual(self.names("hilbret space"), [])

    @skipUnless(IS_POSTGRES, "fuzzy search needs Postgres (pg_trgm)")
    def test_typo_matched_on_postgres(self):
        self.assertEqual(self.names("hilbret space")[0], "hilbert-space")
