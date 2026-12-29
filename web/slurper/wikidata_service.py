import logging
import time
from typing import Optional

import requests

from web.settings import MATHSWITCH_CONTACT_EMAIL

SPARQL_URL = "https://query.wikidata.org/sparql"
RETRY_DELAYS = [5, 10, 30, 60]


def get_headers():
    return {
        "User-Agent": f"MathSwitch/1.0 ({MATHSWITCH_CONTACT_EMAIL})",
        "Accept": "application/json",
        "Accept-Language": "en-US,en;q=0.9",
    }


def run_sparql_query(query: str, label: str) -> Optional[list[dict]]:
    """Return the result bindings, or None if every attempt failed."""
    max_retries = len(RETRY_DELAYS) + 1
    for attempt in range(max_retries):
        try:
            # POST, because a query that lists many items is too long for a URL
            response = requests.post(
                SPARQL_URL,
                data={"format": "json", "query": query},
                headers=get_headers(),
                timeout=(10, 120),
            )
            if response.status_code in (429, 500, 502, 503, 504):
                if attempt < max_retries - 1:
                    delay = RETRY_DELAYS[attempt]
                    logging.info(
                        f"[{label}] retryable status "
                        f"{response.status_code}, "
                        f"waiting {delay}s..."
                    )
                    time.sleep(delay)
                    continue
                logging.error(
                    f"[{label}] giving up after {max_retries} attempts "
                    f"(status {response.status_code})"
                )
                return None

            response.raise_for_status()
            return response.json()["results"]["bindings"]

        except requests.exceptions.RequestException as e:
            if attempt < max_retries - 1:
                delay = RETRY_DELAYS[attempt]
                logging.info(f"[{label}] request failed ({e}), retrying in {delay}s...")
                time.sleep(delay)
            else:
                logging.error(f"[{label}] giving up after {max_retries} attempts: {e}")
    return None
