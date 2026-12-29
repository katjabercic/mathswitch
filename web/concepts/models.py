import logging
from collections import defaultdict

from concepts.utils import (
    UnionFind,
    humanize_concept_name,
    normalize_concept_name,
    search_variants,
)
from django.db import connections, models
from django.db.models import Q
from django.db.utils import IntegrityError


class Domain(models.TextChoices):
    MATHEMATICS = "math", "Mathematics"
    PHYSICS = "phys", "Physics"


class ConceptQuerySet(models.QuerySet):
    def search(self, query):
        """Concepts whose ``normal_name`` matches ``query``.

        On Postgres this is a fuzzy trigram search (pg_trgm) ranked by
        similarity; elsewhere it falls back to substring matching.
        """
        variants = search_variants(query)
        name_filter = Q()
        for variant in variants:
            name_filter |= Q(normal_name__contains=variant)
        if connections[self.db].vendor != "postgresql":
            return self.filter(name_filter)

        from django.contrib.postgres.search import TrigramSimilarity

        for variant in variants:
            name_filter |= Q(normal_name__trigram_similar=variant)
        return (
            self.filter(name_filter)
            .annotate(
                similarity=TrigramSimilarity(
                    "normal_name", normalize_concept_name(query)
                )
            )
            .order_by("-similarity", "normal_name")
        )


class Concept(models.Model):
    objects = ConceptQuerySet.as_manager()

    name = models.CharField(max_length=200, null=True)
    normal_name = models.CharField(max_length=200, null=True)
    description = models.TextField(null=True)
    domain = models.CharField(
        max_length=4, choices=Domain.choices, default=Domain.MATHEMATICS
    )

    class Meta:
        ordering = ["name", "description"]
        constraints = [
            models.UniqueConstraint(fields=["normal_name"], name="unique_normal_name")
        ]

    @property
    def display_name(self):
        """Human-readable label for the UI, derived on the fly from ``name``.

        This is a transient field (no database column): it is computed at
        access time and is not stored or queryable. ``name`` remains the raw
        source label and ``normal_name`` the canonical slug used for routing.
        """
        return humanize_concept_name(self.name)


class LinkQuerySet(models.QuerySet):
    def same_name_last(self):
        """Links stated by a source before those that only compare names."""
        return self.annotate(
            is_same_name=models.Case(
                models.When(label=Link.Label.NAME_EQ, then=1),
                default=0,
                output_field=models.IntegerField(),
            )
        ).order_by("is_same_name", "id")

    def to_tuples(self):
        for link in self:
            yield (link.source, link.destination)


class ItemQuerySet(models.QuerySet):
    def eligible(self):
        """Items that may become concepts and be shown in the UI."""
        return self.filter(is_reference=False)

    def for_relationship_import(
        self, domain=None, identifiers=None, include_synced=False
    ):
        """Wikidata items whose relationships should be loaded.

        Items named in ``identifiers`` are included even if already synced.
        """
        items = self.eligible().filter(source=Item.Source.WIKIDATA)
        if domain:
            items = items.filter(domain=domain)
        if identifiers:
            items = items.filter(identifier__in=identifiers)
        elif not include_synced:
            items = items.filter(relationships_synced_at__isnull=True)
        return items.only("id", "source", "identifier", "domain").order_by("id")

    def create_singleton_concepts(self):
        different = ItemRelationship.objects.different_item_ids()
        for item in self:
            self._assign_concept(item.to_concept(), [item], different)

    def create_concepts(self):
        def take_first(lst):
            return next(filter(lambda x: x is not None, lst), None)

        relationships = ItemRelationship.objects.different_from()
        different = relationships.different_item_ids()
        components = UnionFind(
            self.all(),
            Link.objects.same_name_last().to_tuples(),
            conflicts=relationships.to_tuples(),
        )
        for concept_items in components.get_item_components(sort_key=Item.Source.key()):
            name = take_first([item.name for item in concept_items])
            new_concept = Concept(
                name=name,
                normal_name=normalize_concept_name(name),
                description=take_first([item.description for item in concept_items]),
                domain=(
                    take_first([item.domain for item in concept_items])
                    or Domain.MATHEMATICS
                ),
            )
            self._assign_concept(new_concept, concept_items, different)

    @staticmethod
    def _assign_concept(concept, items, different):
        """Put ``items`` in ``concept``, or in the existing concept of that name.

        If the existing concept has an item that is different from ``items``
        (see ``different_item_ids``), the new one is kept apart under a name
        extended with the identifier of its first item.
        """

        def find_existing():
            return Concept.objects.filter(normal_name=concept.normal_name).first()

        existing = find_existing()
        different_ids = set().union(*(different.get(item.pk, ()) for item in items))
        if (
            existing
            and different_ids
            and Item.objects.filter(concept=existing, pk__in=different_ids).exists()
        ):
            suffix = normalize_concept_name(items[0].identifier)
            concept.normal_name = f"{concept.normal_name}-{suffix}"
            existing = find_existing()
        if existing:
            logging.warning(f" A concept named '{concept.name}' already exists.")
            concept = existing
        else:
            concept.save()
        for item in items:
            item.concept = concept
            item.save(update_fields=["concept"])


class Item(models.Model):
    Domain = Domain

    class Source(models.TextChoices):
        WIKIDATA = "Wd", "Wikidata"
        NLAB = "nL", "nLab"
        MATHWORLD = "MW", "MathWorld"
        PROOF_WIKI = "PW", "ProofWiki"
        ENCYCLOPEDIA_OF_MATHEMATICS = "EoM", "Encyclopedia of Mathematics"
        WIKIPEDIA_EN = "WpEN", "Wikipedia (English)"
        AGDA_UNIMATH = "AUm", "Agda Unimath"
        LMFDB = "LMF", "The L-functions and modular forms database"
        HOUSE_OF_GRAPHS = "HoG", "House of Graphs"
        OEIS = "OEIS", "The On-Line Encyclopedia of Integer Sequences"

        @staticmethod
        def key():
            SOURCES = [
                Item.Source.WIKIDATA,
                Item.Source.WIKIPEDIA_EN,
                Item.Source.NLAB,
                Item.Source.MATHWORLD,
                Item.Source.PROOF_WIKI,
                Item.Source.ENCYCLOPEDIA_OF_MATHEMATICS,
                Item.Source.AGDA_UNIMATH,
                Item.Source.LMFDB,
                Item.Source.HOUSE_OF_GRAPHS,
                Item.Source.OEIS,
            ]
            return lambda item: SOURCES.index(item.source)

    domain = models.CharField(
        max_length=4, choices=Domain.choices, default=Domain.MATHEMATICS
    )
    source = models.CharField(max_length=4, choices=Source.choices)
    identifier = models.CharField(max_length=300)
    url = models.URLField(max_length=300)
    name = models.CharField(max_length=300, null=True)
    description = models.TextField(null=True)
    keywords = models.TextField(null=True, blank=True)
    article_text = models.TextField(null=True, blank=True)
    aliases = models.TextField(null=True, blank=True)
    meta = models.TextField(null=True, blank=True)
    is_reference = models.BooleanField(
        default=False,
        help_text="Known only as the target of a relationship; never a concept.",
    )
    relationships_synced_at = models.DateTimeField(null=True, blank=True)
    concept = models.ForeignKey(
        Concept,
        models.SET_NULL,
        blank=True,
        null=True,
    )
    objects = ItemQuerySet.as_manager()

    class Meta:
        ordering = ["name", "source", "identifier"]
        unique_together = ["source", "identifier"]

    def take_over_reference(self):
        """Make saving this new item fill in its reference item, if there is one.

        Keeps the row, and so the relationships that point to it.
        """
        reference = Item.objects.filter(
            source=self.source, identifier=self.identifier, is_reference=True
        ).first()
        if reference is not None:
            self.pk = reference.pk
            self._state.adding = False

    def to_dict(self):
        normal_name = self.concept.normal_name if self.concept_id else None
        return {
            "name": self.name,
            "normal_name": normal_name or self.name,
            "display_name": humanize_concept_name(self.name),
            "source": self.get_source_display(),
            "url": self.url,
        }

    def get_linked_items(self):
        linked_destinations = Link.objects.filter(source=self.id).map(
            lambda link: link.destination
        )
        linked_sources = Link.objects.filter(destination=self.id).map(
            lambda link: link.source
        )
        return set(linked_sources + linked_destinations)

    def get_linked_item_urls(self):
        return [i.get_url() for i in self.get_linked_items()]

    def to_concept(self):
        return Concept(
            name=self.name,
            normal_name=normalize_concept_name(self.name),
            description=self.description,
            domain=self.domain,
        )

    def __str__(self):
        if self.name:
            return f"{self.get_source_display()}: {self.identifier} ({self.name})"
        else:
            return f"{self.get_source_display()}: {self.identifier}"


class Link(models.Model):
    class Label(models.TextChoices):
        WIKIDATA = "Wd", "Wikidata"
        AGDA_UNIMATH = "AUm", "Agda Unimath"
        NAME_EQ = "eq", "same name"

    source = models.ForeignKey(
        Item, on_delete=models.CASCADE, related_name="outgoing_items"
    )
    destination = models.ForeignKey(
        Item, on_delete=models.CASCADE, related_name="incoming_items"
    )
    label = models.CharField(max_length=4, choices=Label.choices)
    objects = LinkQuerySet.as_manager()

    class Meta:
        ordering = ["source", "destination", "label"]
        unique_together = ["source", "destination", "label"]

    @staticmethod
    def save_new(source: Item, destination: Item, label: Label):
        try:
            new_link = Link.objects.create(
                source=source, destination=destination, label=label
            )
            new_link.save()
        except IntegrityError:
            logging.log(
                logging.INFO,
                f" Link from {source} to {destination} repeated in {label}.",
            )

    def __str__(self):
        return f"{self.source} -[{self.get_label_display()}]-> {self.destination}"


class Relationship(models.Model):
    """A kind of relationship between items, e.g. Wikidata's "studied by"."""

    WD_DIFFERENT_FROM = "P1889"
    STUDIES = "studies"
    # How a Wikidata relationship reads from its target; symmetric ones are absent.
    WD_INVERSE_NAMES = {
        "P2579": STUDIES,
        "P2578": "studied by",
        "P279": "has subclass",
        "P31": "has instance",
        "P361": "has part(s)",
        "P527": "part of",
        "P1269": "has facet",
    }
    # Names that mean the same as an inverse name above.
    WD_NAMES = {"P2578": STUDIES}

    source = models.CharField(max_length=4, choices=Item.Source.choices)
    identifier = models.CharField(max_length=300)
    url = models.URLField(max_length=300)
    name = models.CharField(max_length=300)
    description = models.TextField(null=True, blank=True)

    class Meta:
        ordering = ["name", "source", "identifier"]
        constraints = [
            models.UniqueConstraint(
                fields=["source", "identifier"], name="unique_relationship"
            )
        ]

    def __str__(self):
        return f"{self.get_source_display()}: {self.identifier} ({self.name})"


class ItemRelationshipQuerySet(models.QuerySet):
    def different_from(self):
        """Pairs of items that Wikidata says must not be confused."""
        return self.filter(
            relationship__source=Item.Source.WIKIDATA,
            relationship__identifier=Relationship.WD_DIFFERENT_FROM,
        )

    def different_item_ids(self):
        """Map each item id to the ids of the items it is different from."""
        different = defaultdict(set)
        pairs = self.different_from().values_list("source_item_id", "target_item_id")
        for source_id, target_id in pairs:
            if source_id != target_id:
                different[source_id].add(target_id)
                different[target_id].add(source_id)
        return different

    def related_concepts(self, concepts, domains):
        """Concepts related to ``concepts``, in either direction.

        Returns ``{concept id: {relationship name: {normal_name: name}}}``, where
        the relationship name reads from the given concept. Reference items have
        no concept, so they are left out.
        """
        related = defaultdict(lambda: defaultdict(dict))
        ids = [concept.pk for concept in concepts]
        for this, other, names in (
            ("source_item", "target_item", Relationship.WD_NAMES),
            ("target_item", "source_item", Relationship.WD_INVERSE_NAMES),
        ):
            rows = (
                self.filter(
                    **{
                        f"{this}__concept__in": ids,
                        f"{other}__concept__domain__in": domains,
                    }
                )
                .exclude(**{f"{this}__concept": models.F(f"{other}__concept")})
                .order_by("relationship__name", f"{other}__concept__name")
                .values_list(
                    f"{this}__concept",
                    "relationship__identifier",
                    "relationship__name",
                    f"{other}__concept__normal_name",
                    f"{other}__concept__name",
                )
            )
            for concept_id, identifier, relationship_name, normal_name, name in rows:
                label = names.get(identifier, relationship_name)
                related[concept_id][label][normal_name] = humanize_concept_name(name)
        return related

    def to_tuples(self):
        for relationship in self.select_related("source_item", "target_item"):
            yield (relationship.source_item, relationship.target_item)


class ItemRelationship(models.Model):
    """``source_item`` -[``relationship``]-> ``target_item``.

    Unlike ``Link``, this does not mean that the items are the same concept.
    """

    source_item = models.ForeignKey(
        Item, on_delete=models.CASCADE, related_name="outgoing_relationships"
    )
    relationship = models.ForeignKey(
        Relationship, on_delete=models.CASCADE, related_name="item_relationships"
    )
    target_item = models.ForeignKey(
        Item, on_delete=models.CASCADE, related_name="incoming_relationships"
    )
    objects = ItemRelationshipQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source_item", "relationship", "target_item"],
                name="unique_item_relationship",
            )
        ]

    def __str__(self):
        return f"{self.source_item} -[{self.relationship.name}]-> {self.target_item}"


class CategorizerResult(models.Model):
    """
    Stores the result of categorizing an item using an LLM.
    """

    item = models.ForeignKey(
        Item, on_delete=models.CASCADE, related_name="categorizer_results"
    )
    llm_type = models.CharField(max_length=100)
    raw_result = models.TextField()
    result_answer = models.BooleanField()
    result_confidence = models.IntegerField()
    session_name = models.TextField(null=True, blank=True, default=None)
    reasoning = models.TextField(null=True, blank=True, default=None)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["item", "llm_type"]),
            models.Index(fields=["result_answer"]),
            models.Index(fields=["result_confidence"]),
        ]

    def __str__(self):
        return (
            f"{self.item} - {self.llm_type}: "
            f"{self.result_answer} ({self.result_confidence}%)"
        )
