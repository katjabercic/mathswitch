from concepts.models import Item
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q


class Command(BaseCommand):
    @transaction.atomic
    def handle(self, *args, **options):
        # start clean, so that items merged by an earlier run can be separated
        Item.objects.exclude(concept=None).update(concept=None)

        print("compute singletons")
        # all items that do not appear in an edge are components
        singletons = Item.objects.eligible().filter(
            incoming_items__isnull=True, outgoing_items__isnull=True
        )
        singletons.create_singleton_concepts()

        print("compute non-singletons")
        # now deal with those that do not have a concept yet
        nonsingletons = (
            Item.objects.eligible()
            .filter(Q(incoming_items__isnull=False) | Q(outgoing_items__isnull=False))
            .distinct()
        )
        nonsingletons.create_concepts()
