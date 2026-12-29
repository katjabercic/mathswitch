from concepts.models import Item
from django.core.management.base import BaseCommand
from slurper.source_wikidata_relationships import WD_RELATIONSHIP_SLURPER
from slurper.utils import positive_int

from web.settings import WIKIDATA_RELATIONSHIP_BATCH_SIZE


class Command(BaseCommand):
    help = "Load missing Wikidata relationships for Wikidata items in the database."

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit", type=positive_int, help="Max number of items to process"
        )
        parser.add_argument(
            "--batch-size",
            type=positive_int,
            default=WIKIDATA_RELATIONSHIP_BATCH_SIZE,
            help="Items per Wikidata query (default: %(default)s)",
        )
        parser.add_argument(
            "--domain", choices=Item.Domain.values, help="Only items of this domain"
        )
        parser.add_argument(
            "--item",
            action="append",
            metavar="QID",
            help="Only this Wikidata item, even if already loaded (repeatable)",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Also check items whose relationships were already loaded",
        )

    def handle(self, *args, **options):
        items = Item.objects.for_relationship_import(
            domain=options["domain"],
            identifiers=options["item"],
            include_synced=options["force"],
        )[: options["limit"]]
        created = WD_RELATIONSHIP_SLURPER.save_relationships(
            items, batch_size=options["batch_size"]
        )
        self.stdout.write(f"Added {created} relationships.")
