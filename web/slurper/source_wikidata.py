import logging
import time
import urllib.parse

import requests
from concepts.models import Item
from django.db.utils import IntegrityError
from slurper.source_wikidata_relationships import WD_RELATIONSHIP_SLURPER
from slurper.wd_raw_item import WD_OTHER_SOURCES, BaseWdRawItem
from slurper.wikidata_service import get_headers, run_sparql_query

from web.settings import (
    IMPORT_MATH_ENTITIES,
    IMPORT_PHYSICS_ENTITIES,
    MATHSWITCH_CONTACT_EMAIL,
    WIKIDATA_PAGE_SIZE,
)

# Wikipedia API contact email (required by Wikipedia API guidelines)
# Set to None to disable Wikipedia article fetching
_missing_email_logged = False

# Wikidata entities to exclude from queries
KNOWN_EXCLUDED_CATEGORIES = [
    # Natural numbers
    "wd:Q21199",
    # positive integers
    "wd:Q28920044",
    "wd:Q16317911",
    # countries
    "wd:Q6256",
    # philosophical concepts
    "wd:Q714737",
]


def _load_excluded_categories_from_results():
    """
    Load Wikidata identifiers of items that have been categorized as "no"
    with confidence > 49%, to be excluded from future queries.

    Returns a list of Wikidata entity IDs in the format ["wd:Q12345", ...].
    """
    try:
        from concepts.models import CategorizerResult
        from django.db.models import Avg

        excluded_items = (
            CategorizerResult.objects.filter(
                result_answer=False, result_confidence__gt=49
            )
            .values("item__identifier", "item__source")
            .annotate(avg_confidence=Avg("result_confidence"))
            .filter(avg_confidence__gt=49, item__source=Item.Source.WIKIDATA)
            .distinct()
        )

        categories = [f"wd:{item['item__identifier']}" for item in excluded_items]

        if categories:
            logging.log(
                logging.INFO,
                f"Loaded {len(categories)} excluded categories "
                f"from categorizer results",
            )

        return categories
    except Exception as e:
        logging.log(
            logging.DEBUG, f"Could not load excluded categories from results: {e}"
        )
        return []


RESULT_EXCLUDED_CATEGORIES = _load_excluded_categories_from_results()

EXCLUDED_CATEGORIES = KNOWN_EXCLUDED_CATEGORIES + RESULT_EXCLUDED_CATEGORIES


class WikidataSlurper:
    """Fetches concepts from Wikidata in two steps.

    1. ``fetch_ids`` finds the matching items, without humans and the excluded
       categories.
    2. ``fetch_details`` loads label, description, aliases, image, Wikipedia
       article and external identifiers for one batch of items.

    Doing both in one query exceeds the 60 s limit of the Wikidata endpoint.
    """

    # Every failed batch has already been retried.
    MAX_CONSECUTIVE_FAILURES = 3

    def __init__(self, source, query, domain=Item.Domain.MATHEMATICS):
        self.source = source
        self.domain = domain
        self.query = query
        self.page_size = WIKIDATA_PAGE_SIZE
        self.limit = None

    def build_ids_query(self):
        return (
            "SELECT DISTINCT ?item WHERE {"
            + self.query
            + """
  FILTER NOT EXISTS {
    VALUES ?excludedType { """
            + " ".join(EXCLUDED_CATEGORIES)
            + """ }
    ?item wdt:P31 ?excludedType .
  }
  # except for humans
  FILTER NOT EXISTS { ?item wdt:P31 wd:Q5 . }
}
"""
        )

    def build_details_query(self, ids):
        return (
            """
SELECT
  DISTINCT ?item ?itemLabel ?itemDescription ?image ?wp_en
  (GROUP_CONCAT(DISTINCT ?itemAltLabel; separator=", ") AS ?aliases)
 """
            + self._sparql_source_vars_select()
            + """
WHERE {
  VALUES ?item { """
            + " ".join(f"wd:{identifier}" for identifier in ids)
            + " }\n"
            + self._sparql_source_vars_triples()
            + """
  OPTIONAL
  { ?item wdt:P18 ?image . }
  OPTIONAL
  {
    ?wp_en rdf:type schema:Article;
      schema:isPartOf <https://en.wikipedia.org/>;
      schema:about ?item .
  }
  OPTIONAL
  { ?item skos:altLabel ?itemAltLabel . FILTER (lang(?itemAltLabel) = "en") }
  # collect the label and description
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}
GROUP BY ?item ?itemLabel ?itemDescription ?image ?wp_en """
            + " ".join([f"?{src['json_key']}" for src in WD_OTHER_SOURCES.values()])
            + """
ORDER BY ?item
"""
        )

    def _sparql_source_vars_select(self):
        def to_var(source_dict):
            return " ?" + source_dict["json_key"]

        return " ".join(map(to_var, WD_OTHER_SOURCES.values()))

    def _sparql_source_vars_triples(self):
        def to_triple(source_dict):
            source_var_triple = "  OPTIONAL\n  { ?item "
            source_var_triple += source_dict["wd_property"]
            source_var_triple += " ?" + source_dict["json_key"]
            source_var_triple += " . }"
            return source_var_triple

        return "\n".join(map(to_triple, WD_OTHER_SOURCES.values()))

    def fetch_ids(self):
        """Return the identifiers of all matching items, or None on failure."""
        rows = run_sparql_query(self.build_ids_query(), self.source.label)
        if rows is None:
            return None
        ids = {row["item"]["value"].split("/")[-1] for row in rows}
        return sorted(ids, key=lambda identifier: int(identifier[1:]))[: self.limit]

    def fetch_details(self, ids):
        """Return raw JSON results for the given items, or None on failure."""
        return run_sparql_query(self.build_details_query(ids), self.source.label)

    def fetch_pages(self):
        """Yield one page of raw JSON results at a time."""
        ids = self.fetch_ids()
        if ids is None:
            logging.error(f"[{self.source.label}] could not find items, skipping.")
            return
        logging.info(f"[{self.source.label}] found {len(ids)} items.")
        failures = 0
        for start in range(0, len(ids), self.page_size):
            if start:
                time.sleep(1)
            end = start + self.page_size
            batch = ids[start:end]
            data = self.fetch_details(batch)
            if data is None:
                logging.error(
                    f"[{self.source.label}] could not load {len(batch)} items "
                    f"({batch[0]} to {batch[-1]})."
                )
                failures += 1
                if failures == self.MAX_CONSECUTIVE_FAILURES:
                    logging.error(
                        f"[{self.source.label}] stopping after {failures} failed "
                        f"batches in a row; "
                        f"{max(len(ids) - end, 0)} items not attempted."
                    )
                    return
                continue
            failures = 0
            logging.info(
                f"[{self.source.label}] loaded {start + len(batch)}/{len(ids)} items."
            )
            yield data

    def get_headers(self):
        return get_headers()

    def fetch_article(self, json_item, index=None, total=None):
        global _missing_email_logged

        # Check if contact email is configured
        if MATHSWITCH_CONTACT_EMAIL is None:
            if not _missing_email_logged:
                logging.log(
                    logging.WARNING,
                    "MATHSWITCH_CONTACT_EMAIL is not set. "
                    "Wikipedia article fetching is disabled. "
                    "Please set MATHSWITCH_CONTACT_EMAIL at the top of "
                    "source_wikidata.py to enable article fetching.",
                )
                _missing_email_logged = True
            return None

        wp_url = json_item["wp_en"]["value"]
        # Decode URL-encoded characters (e.g., %E2%80%93 becomes –)
        article_title = urllib.parse.unquote(wp_url.split("/wiki/")[-1])

        if index is not None and total is not None:
            logging.log(
                logging.INFO,
                f"Fetching Wikipedia article [{index}/{total}]: {article_title}",
            )
        else:
            logging.log(
                logging.INFO,
                f"Fetching Wikipedia article: {article_title}",
            )
        api_url = "https://en.wikipedia.org/w/api.php"
        params = {
            "action": "query",
            "format": "json",
            "titles": article_title,
            "prop": "extracts",
            "explaintext": True,
            "exsectionformat": "plain",
        }
        headers = self.get_headers()
        # Retry logic with exponential backoff
        max_retries = 3
        retry_delay = 1  # Start with 1 second
        success = False
        for attempt in range(max_retries):
            try:
                # Rate limiting: delay between requests (100 req/s max)
                time.sleep(0.01)

                # Timeout: (connect_timeout, read_timeout) in seconds
                response = requests.get(
                    api_url, params=params, headers=headers, timeout=(5, 30)
                )

                # Handle rate limiting
                if response.status_code in (429, 403):
                    if attempt < max_retries - 1:
                        logging.log(
                            logging.WARNING,
                            f"Rate limited for {article_title}, retrying in "
                            f"{retry_delay}s (attempt {attempt + 1}/{max_retries})",
                        )
                        time.sleep(retry_delay)
                        retry_delay *= 2  # Exponential backoff
                        continue
                    else:
                        logging.log(
                            logging.ERROR,
                            f"Failed to fetch {article_title} after "
                            f"{max_retries} attempts (rate limited). Skipping article.",
                        )
                        break

                response.raise_for_status()

                if not response.text:
                    logging.log(
                        logging.WARNING,
                        f"Empty response for Wikipedia article: "
                        f"{article_title}. Skipping article.",
                    )
                    break

                data = response.json()
                pages = data.get("query", {}).get("pages", {})

                # Get the first (and only) page
                for page_id, page_data in pages.items():
                    if "extract" in page_data:
                        success = True
                        return page_data["extract"]

                # Success, break retry loop
                break

            except requests.exceptions.RequestException as e:
                if attempt < max_retries - 1:
                    logging.log(
                        logging.WARNING,
                        f"Request failed for {article_title}: "
                        f"{e}, retrying in {retry_delay}s",
                    )
                    time.sleep(retry_delay)
                    retry_delay *= 2
                else:
                    logging.log(
                        logging.ERROR,
                        f"Failed to fetch {article_title}"
                        f" after {max_retries} attempts: {e}. Skipping article.",
                    )
        if not success and "wp_en" in json_item:
            logging.log(
                logging.INFO,
                f"Article {article_title} will have null value (fetch failed or empty)",
            )

        return None

    def _get_items_from_page(self, page_data):
        for json_item in page_data:
            raw_item = BaseWdRawItem.raw_item(
                self.source, json_item, domain=self.domain
            )
            yield raw_item.to_item()
            if self.source != Item.Source.WIKIDATA:
                raw_item_wd = raw_item.switch_source_to(Item.Source.WIKIDATA)
                if not raw_item_wd.item_exists():
                    yield raw_item_wd.to_item()
            if raw_item.has_source(Item.Source.WIKIPEDIA_EN):
                # Fetch Wikipedia article if available
                if "wp_en" in json_item and "article_text" not in json_item:
                    article_text = self.fetch_article(json_item)
                    if article_text is not None:
                        json_item["article_text"] = {"value": article_text}

                raw_item_wp_en = raw_item.switch_source_to(Item.Source.WIKIPEDIA_EN)
                if not raw_item_wp_en.item_exists():
                    yield raw_item_wp_en.to_item()

    def fetch_all(self):
        """Fetch all pages and return combined raw data."""
        all_data = []
        for page_num, page_data in enumerate(self.fetch_pages(), start=1):
            all_data.extend(page_data)
        logging.info(f"[{self.source.label}] fetched {len(all_data)} items total.")
        return all_data

    def save_items(self):
        raw_data = self.fetch_all()
        total_saved = 0
        new_wikidata_items = []
        for item in self._get_items_from_page(raw_data):
            try:
                item.take_over_reference()
                item.save()
                total_saved += 1
                if item.source == Item.Source.WIKIDATA:
                    new_wikidata_items.append(item)
            except IntegrityError:
                logging.info(
                    f"Item {item.source} {item.identifier} is already in the database."
                )
        logging.info(
            f"[{self.source.label}] save_items finished: {total_saved} items total."
        )
        WD_RELATIONSHIP_SLURPER.save_relationships(new_wikidata_items)

    def save_links(self):
        raw_data = self.fetch_all()
        for json_item in raw_data:
            BaseWdRawItem.raw_item(
                self.source, json_item, domain=self.domain
            ).save_links()
        logging.info(
            f"[{self.source.label}] save_links finished: "
            f"processed {len(raw_data)} items."
        )


SLURPERS = []

if IMPORT_MATH_ENTITIES:
    SLURPERS += [
        WikidataSlurper(Item.Source.WIKIDATA, query)
        for query in [
            """
  # anything part of a topic that is studied by mathematics
  ?item wdt:P31 ?topic .
  ?topic wdt:P2579 wd:Q395 .
""",
            """
  # concepts studied by an area of mathematics
  ?item wdt:P2579 ?area .
  ?area wdt:P31 wd:Q1936384 .
""",
            """
  # concepts of areas of mathematics
  ?item p:P31 ?of .
  ?of ps:P31 wd:Q151885 .
  ?of pq:P642/p:P31/ps:P31 wd:Q1936384 .
""",
        ]
    ]

if IMPORT_PHYSICS_ENTITIES:
    SLURPERS += [
        WikidataSlurper(Item.Source.WIKIDATA, query, domain=Item.Domain.PHYSICS)
        for query in [
            """
  # anything part of a topic that is studied by physics
  ?item wdt:P31 ?topic .
  ?topic wdt:P2579 wd:Q413 .
""",
            """
  # concepts studied by a branch of physics
  ?item wdt:P2579 ?area .
  ?area wdt:P31 wd:Q4162444 .
""",
            """
  # concepts of branches of physics
  ?item p:P31 ?of .
  ?of ps:P31 wd:Q151885 .
  ?of pq:P642/p:P31/ps:P31 wd:Q4162444 .
""",
        ]
    ]

SLURPERS += [
    WikidataSlurper(
        source,
        f"\n  ?item {property['wd_property']} ?{property['json_key']} .\n",
    )
    for source, property in WD_OTHER_SOURCES.items()
]
