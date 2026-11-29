---
name: verify-db
description: Check that a slurper imports correct data by importing a few records into a throwaway database, verifying them and deleting the database. Use after adding or changing a slurper or a model, or when asked to verify imported data. Never touches web/db.sqlite3 or Postgres.
---

# Verify imported data in a throwaway database

`scripts/verify_db.py` does the whole workflow in one run:

1. creates a temporary SQLite database (outside the repo) and points Django at it,
   refusing to continue if it points anywhere else
2. runs migrations
3. imports at most `--limit` records (default 10) from each `--source`, in the
   order given, bypassing the 7-day `SlurperRun` throttle
4. optionally runs `link_same` and `compute_concepts` (`--concepts`)
5. prints counts and data checks
6. deletes the temporary database (unless `--keep`)

## Usage

From the repo root:

```bash
venv/bin/python .claude/skills/verify-db/scripts/verify_db.py --source hog --source agda --limit 10
```

Options:

- `--source {wikidata,hog,agda,lmfdb,oeis}`: repeatable; imported in the order given.
- `--limit N`: max records per source.
- `--concepts`: also run `link_same` + `compute_concepts` and check concepts.
- `--keep`: keep the database for inspection and print its path. Tell the user
  where it is and that they should delete it when done.

Exit code: `0` all checks passed, `1` a check failed, `2` setup or import error.

## Choosing sources

The imports use the network. Pick the sources the change touches, not all of them.

| Source | Speed | Notes |
| --- | --- | --- |
| `hog` | fast | |
| `agda` | fast | downloads the full concept index, saves only N. Links to Wikidata only if Wikidata items exist, so `Item WD … does not exist` warnings are expected without `--source wikidata` first. |
| `wikidata` | slow | uses only the first query, one page of N rows (fetched once, reused for `save_links`). The SPARQL endpoint often returns 500/504/429 even for small limits, because the query sorts the whole result set before `LIMIT`; the slurper retries for about 2 minutes, then gives up with 0 items and "database is not empty" fails. Report that as an external failure, not a bug. Run it in the background. |
| `lmfdb` | needs `lmf` | needs the `lmf` package and access to the LMFDB database. |
| `oeis` | medium | downloads the full names file. Only creates items whose name matches an existing item, so put it **after** another source; alone it imports 0 items. |

Wikidata and OEIS send `MATHSWITCH_CONTACT_EMAIL` from `web/.env`; the script
warns if it's still the placeholder. Ask the user to set it rather than setting it
yourself.

## What the checks cover

- items per source, links per label, recorded slurper runs
- the database is not empty
- items with an empty name or identifier, identifiers with surrounding whitespace
- items whose URL is missing or not http(s)
- duplicate `(source, identifier)` items and duplicate `(source, destination, label)` links
- links from an item to itself
- with `--concepts`: items without a concept, concepts without items

When adding a new source, add a branch to `import_source()` in the script that
truncates the slurper's fetch step to `limit` records, and add it to `SOURCES`.

## Reporting

Report the counts table and every failing check with its examples. For each
failure, say whether it points to a bug in the slurper (e.g. names not parsed),
to bad data at the source, or to an external problem (network, timeouts). Don't
change slurper code to make a check pass without asking. If a check itself
looks wrong, say so.

Don't run imports against the real database to "double-check". The point of
this skill is that the real database is never touched.
