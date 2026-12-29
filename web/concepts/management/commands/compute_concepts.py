from concepts.models import Concept, Item
from django.core.management.base import BaseCommand
from django.db import transaction


class Command(BaseCommand):
    help = "Replace all concepts with newly computed ones, from the items in the DB."

    # One transaction: the site keeps its old concepts until the new ones are ready.
    @transaction.atomic
    def handle(self, *args, **options):
        Item.objects.exclude(concept=None).update(concept=None)
        Concept.objects.all().delete()
        Item.objects.eligible().create_concepts()
        self.stdout.write(f"Computed {Concept.objects.count()} concepts.")
