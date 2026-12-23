---
description: Clear and reimport the whole database with rebuild_db, then report item, link and concept counts before and after.
disable-model-invocation: true
---

Rebuild the mathswitch database with the `rebuild_db` management command and report what changed.

`rebuild_db` deletes the imported data (agda-unimath, LMFDB, House of Graphs, Wikidata, concepts), runs migrations, reimports every source over the network, then runs `link_same` and `compute_concepts`. It is destructive and can take a long time.

## 1. Before running

1. Find out which database will be rebuilt: run
   `venv/bin/python web/manage.py shell -c "from django.db import connection as c; print(c.vendor, c.settings_dict['NAME'], c.settings_dict.get('HOST') or '')"`
   (Don't read `web/.env`.)
2. Record the current counts with the snippet in "Counts" below and save the output.
3. Tell the user which database it is, the current counts, and that the data will be deleted and reimported. If it's SQLite, offer to back it up first with `cp web/db.sqlite3 web/db.sqlite3.bak` (the `.sqlite3` extension keeps it out of git). If it's Postgres, say a backup is up to them (`pg_dump`).
4. Ask the user to confirm. Don't start until they say yes, even if they typed `/rebuild`.

## 2. Run

From the repo root, run `venv/bin/python web/manage.py rebuild_db` in the background (`run_in_background`) and wait for it to finish; don't poll. If it fails, stop and report the error with the last part of the output. Don't rerun individual steps or edit code without asking.

LMFDB is skipped if it ran in the last 7 days; the output says so. That is expected, not an error.

## 3. Report

Run the counts snippet again and report:

- a table of items per source, links per label and concepts, before → after, with the difference
- any source that ended with 0 items, or dropped sharply, as a likely import failure (check the output for errors or HTTP 5xx)
- skipped steps (e.g. LMFDB throttle) and warnings worth knowing about
- items with an "(unknown source)" code: leftovers from a source that was removed from `Item.Source`. `rebuild_db` only clears the sources it knows, so these survive a rebuild; mention them, don't delete them
- how long it took

## Counts

```bash
venv/bin/python web/manage.py shell -c "
from django.db.models import Count
from concepts.models import Concept, Item, Link
src, lab = dict(Item.Source.choices), dict(Link.Label.choices)
for r in Item.objects.values('source').annotate(n=Count('id')).order_by('source'):
    print('item', src.get(r['source'], r['source'] + ' (unknown source)'), r['n'])
for r in Link.objects.values('label').annotate(n=Count('id')).order_by('label'):
    print('link', lab.get(r['label'], r['label'] + ' (unknown label)'), r['n'])
print('concepts', Concept.objects.count())
"
```
