import logging

from django.core.management.base import BaseCommand
from slurper import source_wikidata
from slurper.utils import positive_int


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=positive_int,
            help="Max items per Wikidata query, to try out the import",
        )
        parser.add_argument(
            "--links-only",
            action="store_true",
            help="Only add missing links between items already in the database",
        )

    def handle(self, *args, **options):
        n = len(source_wikidata.SLURPERS)
        for slurper in source_wikidata.SLURPERS:
            slurper.limit = options["limit"]
        if not options["links_only"]:
            for i, slurper in enumerate(source_wikidata.SLURPERS):
                logging.info(f"=== items {i+1}/{n}: {slurper.source.label} ===")
                slurper.save_items()
        for i, slurper in enumerate(source_wikidata.SLURPERS):
            logging.info(f"=== links {i+1}/{n}: {slurper.source.label} ===")
            slurper.save_links()
        logging.info("=== import_wikidata done. ===")
