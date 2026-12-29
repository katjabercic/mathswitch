from collections import Counter

from concepts.models import Concept, Item, ItemRelationship, Relationship
from concepts.utils import normalize_concept_name
from django.shortcuts import get_object_or_404, redirect, render

from web.settings import UI_DOMAINS


def _concepts_in_scope():
    return Concept.objects.filter(domain__in=UI_DOMAINS)


def _items_in_scope():
    return Item.objects.eligible().filter(domain__in=UI_DOMAINS)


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
    items = _items_in_scope()
    context = {
        "concepts": autocomplete_names,
        "number_of_links": {
            "wikidata": items.filter(source=Item.Source.WIKIDATA).count(),
            "wikipedia_en": items.filter(source=Item.Source.WIKIPEDIA_EN).count(),
            "nlab": items.filter(source=Item.Source.NLAB).count(),
            "mathworld": items.filter(source=Item.Source.MATHWORLD).count(),
            "proof_wiki": items.filter(source=Item.Source.PROOF_WIKI).count(),
            "encyclopedia_of_mathematics": items.filter(
                source=Item.Source.ENCYCLOPEDIA_OF_MATHEMATICS
            ).count(),
            "agda_unimath": items.filter(source=Item.Source.AGDA_UNIMATH).count(),
            "lmfdb": items.filter(source=Item.Source.LMFDB).count(),
            "house_of_graphs": items.filter(source=Item.Source.HOUSE_OF_GRAPHS).count(),
            "oeis": items.filter(source=Item.Source.OEIS).count(),
        },
    }
    return render(request, "index.html", context)


def data_sources(request):
    return render(request, "data_sources.html")


def search(request):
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
    context = {
        "query": query,
        "related": _related_to_search(query, concepts),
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
            for concept in concepts
        ],
    }
    return render(request, "results.html", context)
