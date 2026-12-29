"""Import a few records into a throwaway database and verify them.

Creates a temporary SQLite database, runs migrations, imports at most --limit
records from each requested source, runs data checks and deletes the database.
The real database (web/db.sqlite3 or Postgres) is never touched.

Usage (from the repo root):
    venv/bin/python .claude/skills/verify-db/scripts/verify_db.py \
        --source hog --source agda --limit 10 [--concepts] [--keep]

Exit code: 0 if all checks pass, 1 if a check fails, 2 on setup/import errors.
"""

import argparse
import inspect
import itertools
import logging
import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
WEB_DIR = REPO_ROOT / "web"

SOURCES = ["wikidata", "hog", "agda", "lmfdb", "oeis"]


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--source",
        action="append",
        choices=SOURCES,
        required=True,
        help="Source to import (repeatable; imported in the given order).",
    )
    parser.add_argument(
        "--limit", type=int, default=10, help="Max records per source (default 10)."
    )
    parser.add_argument(
        "--concepts",
        action="store_true",
        help="Also run link_same and compute_concepts, and check concepts.",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="Keep the temporary database and print its path.",
    )
    return parser.parse_args()


def setup_django(db_path: Path):
    """Configure Django to use only the throwaway SQLite file."""
    os.environ["USE_POSTGRES"] = "False"  # env vars override web/.env
    os.environ["USE_PGVECTOR"] = "False"  # don't connect to the vector database
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "web.settings")
    sys.path.insert(0, str(WEB_DIR))

    from django.conf import settings

    settings.DATABASES.pop("vectors", None)
    settings.DATABASES["default"] = {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": str(db_path),
    }

    import django

    django.setup()

    from django.db import connection

    # Hard guard: never run migrations or imports against anything else.
    if Path(connection.settings_dict["NAME"]) != db_path:
        raise RuntimeError(
            f"Refusing to continue: Django points at "
            f"{connection.settings_dict['NAME']}, not {db_path}"
        )


def call_save_items(slurper):
    """Call save_items, bypassing the 7-day throttle where it exists."""
    if "force" in inspect.signature(slurper.save_items).parameters:
        slurper.save_items(force=True)
    else:
        slurper.save_items()


def import_source(name: str, limit: int):
    """Import at most `limit` records by truncating the slurper's fetch step."""
    if name == "wikidata":
        from slurper import source_wikidata

        if not source_wikidata.SLURPERS:
            raise RuntimeError("No Wikidata slurpers enabled (IMPORT_MATH_ENTITIES)")
        # Only the first query, one page of `limit` rows.
        slurper = source_wikidata.SLURPERS[0]
        slurper.page_size = limit
        original_fetch_pages = slurper.fetch_pages
        slurper.fetch_pages = lambda: itertools.islice(original_fetch_pages(), 1)
        # save_items and save_links both call fetch_all; fetch once and reuse,
        # so the SPARQL endpoint is queried once (it rate-limits with 429s).
        fetched = slurper.fetch_all()
        slurper.fetch_all = lambda: fetched
        slurper.save_items()
        slurper.save_links()

    elif name == "hog":
        from slurper import source_house_of_graphs

        slurper = source_house_of_graphs.HOG_SLURPER
        original = slurper.fetch_invariant_model_list
        slurper.fetch_invariant_model_list = lambda: original()[:limit]
        call_save_items(slurper)

    elif name == "agda":
        # Importing this module downloads the full concept index.
        from slurper import source_agda_unimath

        slurper = source_agda_unimath.AU_SLURPER
        slurper.raw_data = slurper.raw_data[:limit]
        call_save_items(slurper)

    elif name == "lmfdb":
        from slurper import source_lmfdb

        slurper = source_lmfdb.LMFDB_SLURPER
        original = slurper.fetch_rows
        slurper.fetch_rows = lambda: itertools.islice(original(), limit)
        call_save_items(slurper)

    elif name == "oeis":
        # OEIS only creates items whose name matches an item already in the
        # database, so import another source first. Pre-filter the lines to
        # those that can match, then cap at `limit` (avoids ~400k DB queries).
        from concepts.models import Item
        from slurper import source_oeis

        slurper = source_oeis.OEIS_SLURPER
        names = {
            n.lower()
            for n in Item.objects.exclude(source=Item.Source.OEIS)
            .exclude(name=None)
            .values_list("name", flat=True)
        }
        original = slurper.parse_names

        def matching_lines(raw):
            for identifier, description in original(raw):
                candidate = slurper.extract_candidate_name(description)
                if candidate and candidate.lower() in names:
                    yield identifier, description

        slurper.parse_names = lambda raw: itertools.islice(matching_lines(raw), limit)
        call_save_items(slurper)


def run_checks(with_concepts: bool) -> bool:
    """Print a report and return True if every check passed."""
    from concepts.models import Concept, Item, Link
    from django.db.models import Count, F, Q
    from slurper.models import SlurperRun

    ok = True
    source_labels = dict(Item.Source.choices)
    link_labels = dict(Link.Label.choices)

    def check(label, failures, show=5):
        nonlocal ok
        failures = list(failures)
        status = "PASS" if not failures else "FAIL"
        print(f"  [{status}] {label}" + (f": {len(failures)}" if failures else ""))
        for f in failures[:show]:
            print(f"         - {f}")
        if failures:
            ok = False

    print("\nItems per source:")
    counts = Item.objects.values("source").annotate(n=Count("id")).order_by("source")
    for row in counts:
        print(f"  {source_labels.get(row['source'], row['source']):<20} {row['n']}")
    print(f"  {'total':<20} {Item.objects.count()}")

    print("\nLinks per label:")
    for row in Link.objects.values("label").annotate(n=Count("id")).order_by("label"):
        print(f"  {link_labels.get(row['label'], row['label']):<20} {row['n']}")
    print(f"  {'total':<20} {Link.objects.count()}")

    print("\nSlurper runs recorded:")
    for run in SlurperRun.objects.all():
        print(f"  {run.source:<20} {run.last_succeeded_at:%Y-%m-%d %H:%M}")

    print("\nChecks:")
    check("database is not empty", [] if Item.objects.exists() else ["no items"])
    check(
        "items with empty name",
        Item.objects.eligible()
        .filter(Q(name=None) | Q(name=""))
        .values_list("source", "identifier"),
    )
    check(
        "items with empty identifier",
        Item.objects.filter(identifier="").values_list("source", "url"),
    )
    check(
        "identifiers with surrounding whitespace",
        [
            (s, i)
            for s, i in Item.objects.values_list("source", "identifier")
            if i != i.strip()
        ],
    )
    check(
        "items with missing or non-http(s) url",
        Item.objects.exclude(
            Q(url__startswith="http://") | Q(url__startswith="https://")
        ).values_list("source", "identifier", "url"),
    )
    check(
        "duplicate (source, identifier)",
        Item.objects.values("source", "identifier")
        .annotate(n=Count("id"))
        .filter(n__gt=1)
        .values_list("source", "identifier", "n"),
    )
    check(
        "links from an item to itself",
        Link.objects.filter(source=F("destination")).values_list(
            "source__identifier", "label"
        ),
    )
    check(
        "duplicate (source, destination, label) links",
        Link.objects.values("source", "destination", "label")
        .annotate(n=Count("id"))
        .filter(n__gt=1)
        .values_list("source", "destination", "label"),
    )

    if with_concepts:
        print(f"\nConcepts: {Concept.objects.count()}")
        check(
            "items without a concept",
            Item.objects.eligible()
            .filter(concept=None)
            .values_list("source", "identifier"),
        )
        check(
            "concepts without items",
            Concept.objects.annotate(n=Count("item"))
            .filter(n=0)
            .values_list("id", "name"),
        )

    return ok


def main():
    args = parse_args()
    if args.limit < 1:
        sys.exit("--limit must be at least 1")

    tmp_dir = Path(tempfile.mkdtemp(prefix="mathswitch-verify-"))
    db_path = tmp_dir / "verify.sqlite3"
    exit_code = 2
    try:
        setup_django(db_path)
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

        from django.conf import settings
        from django.core.management import call_command

        if {"wikidata", "oeis"} & set(args.source) and (
            settings.MATHSWITCH_CONTACT_EMAIL == "my@email.com"
        ):
            logging.warning(
                "MATHSWITCH_CONTACT_EMAIL is not set in web/.env; "
                "Wikidata/OEIS requests will send the placeholder address."
            )

        print(f"Throwaway database: {db_path}")
        call_command("migrate", verbosity=0)

        for name in args.source:
            print(f"\n=== importing {name} (limit {args.limit}) ===")
            import_source(name, args.limit)

        if args.concepts:
            print("\n=== link_same + compute_concepts ===")
            call_command("link_same")
            call_command("compute_concepts")

        exit_code = 0 if run_checks(args.concepts) else 1
        print("\nResult:", "ALL CHECKS PASSED" if exit_code == 0 else "CHECKS FAILED")
    except Exception:
        traceback.print_exc()
        print("\nResult: ERROR during setup or import", file=sys.stderr)
    finally:
        if args.keep:
            print(f"\nKept database at {db_path} (delete it when done).")
        else:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            print(f"\nDeleted {tmp_dir}")
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
