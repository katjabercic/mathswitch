import logging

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
    def to_tuples(self):
        for link in self:
            yield (link.source, link.destination)


class ItemQuerySet(models.QuerySet):
    def create_singleton_concepts(self):
        for item in self:
            try:
                new_concept = item.to_concept()
                new_concept.save()
            except IntegrityError:
                logging.log(
                    logging.WARNING,
                    f" A concept named '{new_concept.name}' already exists.",
                )
                new_concept = Concept.objects.get(normal_name=new_concept.normal_name)
            item.concept = new_concept
            item.save()

    def create_concepts(self):
        def take_first(lst):
            return next(filter(lambda x: x is not None, lst), None)

        components = UnionFind(self.all(), Link.objects.all().to_tuples())
        for concept_items in components.get_item_components(sort_key=Item.Source.key()):
            name = take_first([item.name for item in concept_items])
            normal_name = normalize_concept_name(name)
            description = take_first([item.description for item in concept_items])
            domain = (
                take_first([item.domain for item in concept_items])
                or Domain.MATHEMATICS
            )
            new_concept = Concept(
                name=name,
                normal_name=normal_name,
                description=description,
                domain=domain,
            )
            try:
                new_concept.save()
            except IntegrityError:
                logging.log(
                    logging.WARNING,
                    f" A concept named '{new_concept.name}' already exists.",
                )
                new_concept = Concept.objects.get(normal_name=normal_name)
            for item in concept_items:
                item.concept = new_concept
                item.save()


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
