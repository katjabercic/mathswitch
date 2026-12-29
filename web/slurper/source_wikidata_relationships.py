import logging
import time
from typing import Iterable, Optional

from concepts.models import Item, ItemRelationship, Relationship
from django.db import transaction
from django.utils import timezone
from slurper.wikidata_service import run_sparql_query

from web.settings import WIKIDATA_RELATIONSHIP_BATCH_SIZE

# Wikidata properties we store: identifier -> (name, description)
WD_RELATIONSHIPS = {
    "P2579": ("studied by", "subject is studied by this science or domain"),
    "P2578": ("is the study of", "the object that an academic field studies"),
    "P279": (
        "subclass of",
        "all instances of this item are instances of that item",
    ),
    "P31": ("instance of", "type to which this subject corresponds/belongs"),
    "P361": ("part of", "object of which the subject is a part"),
    "P527": ("has part(s)", "part of this subject"),
    "P1269": ("facet of", "topic of which this item is an aspect"),
    "P1889": (
        "different from",
        "item that is different from another item, with which it may be confused",
    ),
    "P461": (
        "opposite of",
        "item that is in some way the opposite of this item",
    ),
}


class WikidataRelationshipSlurper:
    """Stores the outgoing Wikidata relationships of items we already have.

    Targets we have not slurped are saved as reference items
    (``Item.is_reference``), which never become concepts.
    """

    LABEL = "Wikidata relationships"
    # Every failed batch has already been retried for about two minutes.
    MAX_CONSECUTIVE_FAILURES = 3

    def build_query(self, items: list[Item]) -> str:
        item_values = " ".join(f"wd:{item.identifier}" for item in items)
        property_values = " ".join(f"(wd:{p} wdt:{p})" for p in WD_RELATIONSHIPS)
        return f"""
SELECT DISTINCT ?item ?property ?target ?targetLabel ?targetDescription
WHERE {{
  VALUES ?item {{ {item_values} }}
  VALUES (?property ?direct) {{ {property_values} }}
  ?item ?direct ?target .
  # skip "unknown value" placeholders
  FILTER(STRSTARTS(STR(?target), "http://www.wikidata.org/entity/Q"))
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en,mul". }}
}}
"""

    def fetch_batch(self, items: list[Item]) -> Optional[list[dict]]:
        return run_sparql_query(self.build_query(items), self.LABEL)

    def save_relationships(
        self,
        items: Iterable[Item],
        batch_size: int = WIKIDATA_RELATIONSHIP_BATCH_SIZE,
    ) -> int:
        """Fetch and store missing relationships; return how many were added."""
        items = list(items)
        if not items:
            return 0
        relationships = self._get_relationships()
        created = failed = consecutive_failures = 0
        for start in range(0, len(items), batch_size):
            if start:
                time.sleep(1)
            end = start + batch_size
            batch = items[start:end]
            rows = self.fetch_batch(batch)
            if rows is None:
                failed += len(batch)
                consecutive_failures += 1
                logging.error(
                    f"[{self.LABEL}] could not load: "
                    f"{', '.join(item.identifier for item in batch)}"
                )
                if consecutive_failures == self.MAX_CONSECUTIVE_FAILURES:
                    logging.error(
                        f"[{self.LABEL}] stopping after {consecutive_failures} "
                        f"failed batches in a row; "
                        f"{max(len(items) - end, 0)} items not attempted."
                    )
                    break
                continue
            consecutive_failures = 0
            created += self._save_batch(batch, rows, relationships)
            logging.info(
                f"[{self.LABEL}] {start + len(batch)}/{len(items)} items processed."
            )
        logging.info(
            f"[{self.LABEL}] finished: {created} relationships added, "
            f"{failed} items failed."
        )
        return created

    def _get_relationships(self) -> dict[str, Relationship]:
        return {
            identifier: Relationship.objects.get_or_create(
                source=Item.Source.WIKIDATA,
                identifier=identifier,
                defaults={
                    "url": f"http://www.wikidata.org/entity/{identifier}",
                    "name": name,
                    "description": description,
                },
            )[0]
            for identifier, (name, description) in WD_RELATIONSHIPS.items()
        }

    @transaction.atomic
    def _save_batch(
        self,
        batch: list[Item],
        rows: list[dict],
        relationships: dict[str, Relationship],
    ) -> int:
        items = {item.identifier: item for item in batch}
        targets = self._get_or_create_targets(items, rows)
        wanted = {
            (
                items[self._entity_id(row["item"])].pk,
                relationships[self._entity_id(row["property"])].pk,
                targets[self._entity_id(row["target"])],
            )
            for row in rows
        }
        item_ids = [item.pk for item in batch]
        existing = set(
            ItemRelationship.objects.filter(source_item__in=item_ids).values_list(
                "source_item_id", "relationship_id", "target_item_id"
            )
        )
        missing = wanted - existing
        ItemRelationship.objects.bulk_create(
            ItemRelationship(
                source_item_id=source_id,
                relationship_id=relationship_id,
                target_item_id=target_id,
            )
            for source_id, relationship_id, target_id in missing
        )
        Item.objects.filter(pk__in=item_ids).update(
            relationships_synced_at=timezone.now()
        )
        return len(missing)

    def _get_or_create_targets(
        self, items: dict[str, Item], rows: list[dict]
    ) -> dict[str, int]:
        """Map target identifiers to item ids, adding reference items if needed."""
        rows_by_target = {self._entity_id(row["target"]): row for row in rows}
        wikidata_items = Item.objects.filter(
            source=Item.Source.WIKIDATA, identifier__in=rows_by_target
        )
        target_ids = dict(wikidata_items.values_list("identifier", "pk"))
        for identifier, row in rows_by_target.items():
            if identifier in target_ids:
                continue
            # The label service returns the identifier when there is no label.
            label = row.get("targetLabel", {}).get("value")
            target = Item.objects.create(
                source=Item.Source.WIKIDATA,
                identifier=identifier,
                url=row["target"]["value"],
                name=label if label != identifier else None,
                description=row.get("targetDescription", {}).get("value"),
                domain=items[self._entity_id(row["item"])].domain,
                is_reference=True,
            )
            target_ids[identifier] = target.pk
        return target_ids

    @staticmethod
    def _entity_id(value: dict) -> str:
        return value["value"].split("/")[-1]


WD_RELATIONSHIP_SLURPER = WikidataRelationshipSlurper()
