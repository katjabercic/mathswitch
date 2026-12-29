from collections import Counter

from concepts.models import Concept, Item, ItemRelationship, Relationship
from concepts.utils import normalize_concept_name
from django.core.paginator import Paginator
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render

from web.settings import UI_DOMAINS

PAGE_SIZE = 100

# Name and website of each source, in the order shown on the homepage.
SOURCE_SITES = {
    Item.Source.WIKIDATA: (
        "Wikidata",
        "https://www.wikidata.org/wiki/Wikidata:Main_Page",
    ),
    Item.Source.WIKIPEDIA_EN: (
        "Wikipedia (EN)",
        "https://en.m.wikipedia.org/wiki/Main_Page",
    ),
    Item.Source.NLAB: ("nLab", "https://ncatlab.org/nlab/show/HomePage"),
    Item.Source.MATHWORLD: ("Mathworld", "https://mathworld.wolfram.com"),
    Item.Source.PROOF_WIKI: ("ProofWiki", "https://proofwiki.org/wiki/Main_Page"),
    Item.Source.ENCYCLOPEDIA_OF_MATHEMATICS: (
        "Encyclopedia of mathematics",
        "https://encyclopediaofmath.org/wiki/Main_Page",
    ),
    Item.Source.AGDA_UNIMATH: (
        "Agda Unimath",
        "https://unimath.github.io/agda-unimath/",
    ),
    Item.Source.LMFDB: ("LMFDB", "https://www.lmfdb.org/"),
    Item.Source.HOUSE_OF_GRAPHS: ("House of Graphs", "https://houseofgraphs.org/"),
    Item.Source.OEIS: ("OEIS", "https://oeis.org/"),
}


def _concepts_in_scope():
    return Concept.objects.filter(domain__in=UI_DOMAINS)


def _items_in_scope():
    return Item.objects.eligible().filter(domain__in=UI_DOMAINS)


def _source_names(concept):
    items = _items_in_scope().filter(concept=concept)
    names = {SOURCE_SITES[item.source][0] for item in items.only("source")}
    return "from " + ", ".join(sorted(names)) if names else ""


def _related_group(name, concepts):
    return {
        "name": name,
        "concepts": [
            {"normal_name": normal_name, "display_name": display_name}
            for normal_name, display_name in sorted(
                concepts.items(), key=lambda concept: concept[1].casefold()
            )
        ],
    }


def _related_to_concept(concept):
    related = ItemRelationship.objects.related_concepts([concept], UI_DOMAINS)
    return [_related_group(*group) for group in related[concept.pk].items()]


def _related_to_search(query, concepts):
    """Concepts related to the one named ``query``, and those studied by a field
    whose name starts with it (``ring`` -> ``ring theory`` -> ``ideal``)."""
    slug = normalize_concept_name(query)
    if not slug:
        return []
    exact = [c for c in concepts if c.normal_name == slug]
    fields = [c for c in concepts if c.normal_name.startswith(f"{slug}-")]
    related = ItemRelationship.objects.related_concepts(exact + fields, UI_DOMAINS)
    groups = [
        _related_group(*group)
        for concept in exact
        for group in related[concept.pk].items()
    ]
    for field in fields:
        studied = related[field.pk].get(Relationship.STUDIES)
        if studied:
            groups.append(_related_group(f"studied by {field.display_name}", studied))
    return groups


def concept(request, name):
    try:
        concept = _concepts_in_scope().get(normal_name=name)
        context = {
            "concept": {
                "normal_name": concept.normal_name,
                "display_name": concept.display_name,
                "description": concept.description,
                "items": [
                    item.to_dict()
                    for item in _items_in_scope().filter(concept=concept.id)
                ],
            },
            "related": _related_to_concept(concept),
            "other_meanings": [
                {
                    "normal_name": other.normal_name,
                    "display_name": other.display_name,
                    "description": other.description or _source_names(other),
                }
                for other in concept.other_meanings()
                if other.domain in UI_DOMAINS
            ],
        }
        # Only when reached via search (carries ?q=) do we offer the broader
        # results list, so direct/linked visits stay clean.
        query = request.GET.get("q")
        if query:
            context["search_query"] = query
        return render(request, "detail.html", context)
    except Concept.DoesNotExist:
        return redirect("/results/" + name)


def home(request):
    # different concepts can share a name: suggest it once
    autocomplete_names = list(
        dict.fromkeys(
            c.display_name for c in _concepts_in_scope() if c.normal_name is not None
        )
    )
    counts = dict(
        _items_in_scope().order_by().values_list("source").annotate(Count("id"))
    )
    context = {
        "concepts": autocomplete_names,
        "sources": [
            {"id": source, "name": name, "url": url, "count": counts.get(source, 0)}
            for source, (name, url) in SOURCE_SITES.items()
        ],
    }
    return render(request, "index.html", context)


def data_sources(request):
    return render(request, "data_sources.html")


def _source_entries(request, source):
    if source not in SOURCE_SITES:
        raise Http404(f"Unknown source: {source}")
    name, url = SOURCE_SITES[source]
    items = (
        _items_in_scope()
        .filter(source=source)
        .select_related("concept")
        .defer("article_text", "keywords", "meta")
        .order_by("name", "id")
    )
    page = Paginator(items, PAGE_SIZE).get_page(request.GET.get("page"))
    context = {
        "source": {"id": source, "name": name, "url": url},
        "page": page,
        "entries": [
            {**item.to_dict(), "has_concept": item.concept_id is not None}
            for item in page
        ],
    }
    return render(request, "source.html", context)


def search(request):
    source = request.GET.get("source")
    if source:
        return _source_entries(request, source)
    search_value = request.GET.get("q") or ""
    slug = normalize_concept_name(search_value)
    return redirect(f"/concept/{slug}?q={slug}")


def redirect_item_to_concept(request, source, identifier):
    # should this be a permanent redirect?
    item = get_object_or_404(_items_in_scope(), source=source, identifier=identifier)
    return redirect("/concept/" + item.concept.normal_name)


def results(request, query):
    concepts = list(_concepts_in_scope().search(query))
    name_counts = Counter(concept.display_name.casefold() for concept in concepts)
    page = Paginator(concepts, PAGE_SIZE).get_page(request.GET.get("page"))
    context = {
        "query": query,
        "page": page,
        "related": _related_to_search(query, concepts) if page.number == 1 else [],
        "results": [
            {
                "normal_name": concept.normal_name,
                "display_name": concept.display_name,
                # tells apart different concepts that share a name
                "description": (
                    concept.description
                    if name_counts[concept.display_name.casefold()] > 1
                    else None
                ),
            }
            for concept in page
        ],
    }
    return render(request, "results.html", context)
