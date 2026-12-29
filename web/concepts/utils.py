from typing import Any, Dict, List, Tuple
from urllib.parse import unquote

from unidecode import unidecode


class UnionFind:
    def __init__(self, items, links, conflicts=()):
        """Initialize union-find with a list of items
        and a list of links given as pairs of items.

        Items in a ``conflicts`` pair never end up in the same component: a link
        that would join them is ignored, so earlier links take precedence."""
        self.item_to_element: Dict[Any, int] = {}
        self.components: Dict[int, List[int]] = {}
        self.element_links: List[Tuple[int, int]] = []
        self.size = len(items)
        self.item_list = list(items)
        self.parent = [i for i in range(self.size)]
        self.rank = [0] * self.size
        for i, item in enumerate(self.item_list):
            self.item_to_element[item] = i
        for link in links:
            elt_link = map(self.item_to_element.get, link)
            self.element_links.append(elt_link)
        # for each root: its elements, and the elements it must stay apart from
        self.members = [{i} for i in range(self.size)]
        self.conflicts = [set() for _ in range(self.size)]
        for conflict in conflicts:
            x, y = map(self.item_to_element.get, conflict)
            if x is not None and y is not None and x != y:
                self.conflicts[x].add(y)
                self.conflicts[y].add(x)
        self._compute_components()

    # find the root element for given element
    def _find_representative(self, x):
        if self.parent[x] != x:
            self.parent[x] = self._find_representative(self.parent[x])
        return self.parent[x]

    def _union(self, root_x, root_y):
        if root_x == root_y:
            return
        if not self.conflicts[root_x].isdisjoint(self.members[root_y]):
            return
        if self.rank[root_x] < self.rank[root_y]:
            root_x, root_y = root_y, root_x
        elif self.rank[root_x] == self.rank[root_y]:
            self.rank[root_x] += 1
        self.parent[root_y] = root_x
        self.members[root_x] |= self.members[root_y]
        self.conflicts[root_x] |= self.conflicts[root_y]

    def _connect_elements(self):
        for link in self.element_links:
            roots = map(self._find_representative, link)
            self._union(*roots)

    def _compute_components(self):
        self._connect_elements()
        for i in range(self.size):
            root = self._find_representative(i)
            if root not in self.components:
                self.components[root] = [i]
            else:
                self.components[root].append(i)

    def get_item_components(self, sort_key):
        def elements_to_sorted_items(elements: List[int]):
            items = list(map(lambda e: self.item_list[e], elements))
            items.sort(key=sort_key)
            return items

        return list(map(elements_to_sorted_items, self.components.values()))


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
