import logging
from collections import defaultdict

from concepts.utils import (
    extend_normal_name,
    group_same_concepts,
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

    def other_meanings(self):
        """Other concepts with the same name, whose URL has an added suffix."""
        slug = normalize_concept_name(self.name)
        if not slug:
            return []
        candidates = (
            Concept.objects.filter(
                Q(normal_name=slug) | Q(normal_name__startswith=f"{slug}-")
            )
            .exclude(pk=self.pk)
            .order_by("normal_name")
        )
        return [c for c in candidates if normalize_concept_name(c.name) == slug]


class LinkQuerySet(models.QuerySet):
    def id_pairs(self):
        return self.values_list("source_id", "destination_id")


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

    def create_concepts(self):
        """Group the items into new concepts (see ``group_same_concepts``)."""
        items = {
            item.pk: item for item in self.defer("article_text", "keywords", "meta")
        }
        groups = group_same_concepts(
            items,
            links=Link.objects.exclude(label=Link.Label.NAME_EQ).id_pairs(),
            same_name=[
                *Link.objects.filter(label=Link.Label.NAME_EQ).id_pairs(),
                *self._same_normal_name_pairs(items.values()),
            ],
            anchors=[
                pk for pk, item in items.items() if item.source == Item.Source.WIKIDATA
            ],
            conflicts=ItemRelationship.objects.different_from().id_pairs(),
        )
        source_key = Item.Source.key()
        groups = [
            sorted(
                (items[pk] for pk in group),
                key=lambda item: (source_key(item), item.numeric_identifier, item.pk),
            )
            for group in groups
        ]
        # When concepts share a name, the first one gets the plain URL: prefer
        # mathematics, then Wikidata, then more sources, then the older item.
        groups.sort(
            key=lambda group: (
                group[0].domain != Domain.MATHEMATICS,
                group[0].source != Item.Source.WIKIDATA,
                -len(group),
                group[0].numeric_identifier,
                group[0].pk,
            )
        )
        used_names = set()
        concepts = []
        for group in groups:
            concept = self._build_concept(group, used_names)
            used_names.add(concept.normal_name)
            concepts.append(concept)
        concepts = Concept.objects.bulk_create(concepts, batch_size=1000)
        for concept, group in zip(concepts, groups):
            for item in group:
                item.concept = concept
        Item.objects.bulk_update(items.values(), ["concept"], batch_size=1000)

    @staticmethod
    def _same_normal_name_pairs(items):
        first_items = {}
        for item in items:
            normal_name = normalize_concept_name(item.name)
            if normal_name:
                yield first_items.setdefault(normal_name, item.pk), item.pk

    @staticmethod
    def _build_concept(items, used_names):
        def take_first(values):
            return next((value for value in values if value is not None), None)

        name = take_first(item.name for item in items)
        slug = normalize_concept_name(name)
        normal_name = slug
        if not slug or slug in used_names:
            first = items[0]
            suffix = (
                normalize_concept_name(first.identifier)
                if first.source == Item.Source.WIKIDATA
                else first.source.lower()
            )
            normal_name = extend_normal_name(slug, suffix)
            if normal_name in used_names:
                normal_name = extend_normal_name(slug, f"{suffix}-{first.pk}")
        return Concept(
            name=name,
            normal_name=normal_name,
            description=take_first(item.description for item in items),
            domain=items[0].domain,
        )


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

    @property
    def numeric_identifier(self):
        """The number in a Wikidata identifier (older items have lower ones)."""
        digits = self.identifier[1:]
        is_wikidata = self.source == Item.Source.WIKIDATA
        return int(digits) if is_wikidata and digits.isdecimal() else 0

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

    def id_pairs(self):
        return self.values_list("source_item_id", "target_item_id")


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
