from collections import defaultdict
from urllib.parse import unquote

from unidecode import unidecode


class UnionFind:
    """Groups elements that describe the same thing.

    ``conflicts`` are pairs that must never end up in the same group; a union
    that would join them is ignored.
    """

    def __init__(self, elements, conflicts=()):
        self.parent = {element: element for element in elements}
        # for each root: its elements, and those it must stay apart from
        self.members = {element: {element} for element in self.parent}
        self.conflicts = defaultdict(set)
        for x, y in conflicts:
            if x in self.parent and y in self.parent and x != y:
                self.conflicts[x].add(y)
                self.conflicts[y].add(x)

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, x, y):
        x, y = self.find(x), self.find(y)
        if x == y or not self.conflicts[x].isdisjoint(self.members[y]):
            return
        if len(self.members[x]) < len(self.members[y]):
            x, y = y, x
        self.parent[y] = x
        self.members[x] |= self.members.pop(y)
        self.conflicts[x] |= self.conflicts.pop(y, set())

    def groups(self):
        return list(self.members.values())


def group_same_concepts(items, links, same_name, anchors, conflicts=()):
    """Group ``items`` that describe the same concept.

    ``links`` are pairs that a source says are the same. ``same_name`` pairs only
    share a name, which is weaker: every one of the ``anchors`` (Wikidata items)
    is a thing of its own, so a name never joins two groups with an anchor. A
    group without an anchor joins the one group with an anchor that shares its
    name, and stays apart if there are several, as its meaning is ambiguous.
    """
    union_find = UnionFind(items, conflicts)

    def known(pairs):
        return [p for p in pairs if all(x in union_find.parent for x in p)]

    for x, y in known(links):
        union_find.union(x, y)

    anchored = {union_find.find(anchor) for anchor in anchors}
    to_anchored = []
    for x, y in known(same_name):
        # unanchored groups join only each other here, so ``anchored`` stays valid
        x_anchored = union_find.find(x) in anchored
        y_anchored = union_find.find(y) in anchored
        if not x_anchored and not y_anchored:
            union_find.union(x, y)
        elif x_anchored != y_anchored:
            to_anchored.append((x, y) if y_anchored else (y, x))

    candidates = defaultdict(set)
    for x, anchored_item in to_anchored:
        candidates[union_find.find(x)].add(union_find.find(anchored_item))
    for group, anchored_groups in candidates.items():
        if len(anchored_groups) == 1:
            union_find.union(group, anchored_groups.pop())
    return union_find.groups()


def extend_normal_name(slug: str, suffix: str) -> str:
    """Append ``suffix`` to a slug, within the 200 characters of ``normal_name``."""
    return f"{slug[:199 - len(suffix)]}-{suffix}".lstrip("-")


def normalize_concept_name(name: str) -> str:
    decoded = unquote(name) if name else ""
    nyoo = unidecode(decoded).replace("_", "-").replace(" ", "-").lower()
    return "".join(filter(lambda x: x.isalnum() or x == "-", nyoo))


# German-umlaut digraphs and the single-letter form unidecode already produces
# for the diacritic itself (ö -> o, ä -> a, ü -> u).
_UMLAUT_DIGRAPHS = (("oe", "o"), ("ae", "a"), ("ue", "u"))


def search_variants(name: str) -> set:
    """Expand a search query into the slugs worth matching against.

    Returns the normalized slug plus a German-digraph-collapsed variant, so a
    typed ``moebius`` also matches a stored ``mobius``. This is query-only: it
    does not touch ``normalize_concept_name`` or any stored data. If new fuzzing
    cases come up, add them here rather than re-normalizing the database.
    """
    base = normalize_concept_name(name)
    collapsed = base
    for digraph, single in _UMLAUT_DIGRAPHS:
        collapsed = collapsed.replace(digraph, single)
    return {base, collapsed}


def humanize_concept_name(name: str) -> str:
    """Turn a raw source name into a human-readable UI label.

    Unlike :func:`normalize_concept_name` (which produces a lowercase, ASCII,
    URL-safe slug for lookups and routing), this keeps the original casing and
    diacritics and only undoes the artifacts of URL-derived names: it
    percent-decodes the string and turns underscores back into spaces.

    Examples:
        ``Sasakian_manifold``   -> ``Sasakian manifold``
        ``M%C3%B6bius_strip``   -> ``Möbius strip``
        ``Möbius strip``        -> ``Möbius strip`` (unchanged)
    """
    return unquote(name).replace("_", " ") if name else ""
