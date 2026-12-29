# mathswitch

Infrastructure for relaying and exchanging mathematical concepts.

For a demonstration of a page with at least one link, see for example `{baseurl}/concept/Schwartz%20space/`.

## Notes on installation and usage

To prepare pyenv (`venv`) make sure to have `pyenv` installed, then run
```bash
make prepare-venv
source venv/bin/activate
```

By default, the Mathswitch uses sqlite3 database, in order to use postgresql there is
a provided `.env.example` config and Docker compose to run the database:
```bash
docker compose up -d
```

To install all the necessary Python packages, run:

```bash
make prepare-web # Which does the necessary steps for env, db, superuser
# OR
pip install -r web/requirements.txt
```

Prepare an environment:
```bash
cp web/.env.example web/.env
```

Next, to create a database, run:

```bash
python web/manage.py migrate
```

In order to use the administrative interface, you need to create an admin user:

```bash
python web/manage.py createsuperuser
```

Finally, populate the database.
  * In order to fetch wikipedia articles and extract keywords from them:
    ```bash
    make install-scispacy
    ```
    then configure your email `MATHSWITCH_CONTACT_EMAIL` in [source_wikidata.py](web/slurper/source_wikidata.py)
    * This is needed
  * Then run the database population (make sure your db is cleared)

 To populate the database run

```bash
python web/manage.py import_wikidata
# OR
make populate-db
```

To try the import with a few items, use `python web/manage.py import_wikidata --limit 1`
(at most one item per Wikidata query).



If you ever want to repopulate the database, you can clear it using

```bash
python web/manage.py clear_wikidata
```

### Wikidata relationships

Wikidata relationships between items ("studied by", "part of", "different from", …)
are stored as `source item -> relationship -> target item`. `import_wikidata` loads
them for the items it adds. For items that are already in the database, run:

```bash
python web/manage.py import_wikidata_relationships
# OR
make import-wikidata-relationships
```

Only missing relationships are added. Items that were already processed are skipped,
so an interrupted run continues where it stopped.

| Option | Meaning |
| --- | --- |
| `--limit N` | process at most N items |
| `--batch-size N` | items per Wikidata query (default: `WIKIDATA_RELATIONSHIP_BATCH_SIZE`, 10) |
| `--domain math\|phys` | only items of this domain |
| `--item Q161172` | only this item, even if already processed (repeatable) |
| `--force` | also check items that were already processed |

Relationship targets we have not imported are stored as items with
`is_reference=True`. They never become concepts and are not shown in the UI.

Concept pages and search results list related concepts. A search also includes concepts
studied by a field whose name starts with the query: `ring` finds what ring theory studies.

#### Adding relationships to an existing (production) database

Back up the database and set `MATHSWITCH_CONTACT_EMAIL` in `web/.env` first. After
deploying the new code, run from the repo root, with the virtualenv active:

```bash
python web/manage.py migrate

# try a few items first, then load the rest
python web/manage.py import_wikidata_relationships --limit 100
python web/manage.py import_wikidata_relationships --batch-size 50

# rebuild the concepts, so that items marked "different from" are separated
python web/manage.py compute_concepts
```

If the import logs `could not load`, run it again to retry the failed items before
rebuilding the concepts.

### Concepts and ambiguous names

`compute_concepts` replaces all concepts with new ones, computed from the items in the
database (nothing is imported). Run it after every import and `link_same`. The old
concepts stay visible until the new ones are ready.

If the database was filled before entries from nLab, MathWorld, ProofWiki, Encyclopedia of
Mathematics and OEIS were linked to their Wikidata items, add those links first. This
takes a few minutes and does not import any items:

```bash
python web/manage.py import_wikidata --links-only
python web/manage.py compute_concepts
```

Items are the same concept if a source links them, unless Wikidata says they are
"different from" each other. Equal names count less: every Wikidata item is a separate
thing, so two of them are never joined because of their name. An entry without a link to
Wikidata joins the Wikidata item with its name, unless there are several.

When concepts share a name, one keeps the plain URL (`/concept/lattice`) and the others
get an identifier (`/concept/lattice-q1096885`). Their pages link to each other under
"Other meanings".

### To run the categorizer
The categorizer is setup to work with several models, divided into free and paid.
All of them are run locally, so expect some performance hits. The models are downloaded when the categorizer is
ran initially, and by default the free models are used.

The database needs to be filled in before running it, so:
```bash
make populate-db
```
then
```bash
make categorize
```

There are some known existing issues that have some inline fixes, such as `gpt2` getting stuck
and returning the same prompt, then few times `---\n\n\n---`.

For more details see [categorizer readme](web/categorizer/README.md).

## Notes for developers

In order to contribute, install [Black](https://github.com/psf/black) and [isort](https://pycqa.github.io/isort/) autoformatters and [Flake8](https://flake8.pycqa.org/) linter.
```bash
make install-dev
```

You can run all three with
```bash
make fix-files
# Or manually
isort .
black .
flake8
```

or set up a Git pre-commit hook by creating `.git/hooks/pre-commit` with the following contents:

```bash
#!/bin/bash

black . && isort . && flake8
```

Each time after you change a model, make sure to create the appropriate migrations:
```bash
python web/manage.py makemigrations
# OR
make create-migrations
```

To update the database with the new model, run:
```bash
python web/manage.py migrate
# OR
make migrate
```

## WD item JSON example

```json
{
    "item": {"type": "uri", "value": "http://www.wikidata.org/entity/Q192276"}, 
    "art": {"type": "uri", "value": "https://en.wikipedia.org/wiki/Measure_(mathematics)"}, 
    "image": {"type": "uri", "value": "http://commons.wikimedia.org/wiki/Special:FilePath/Measure%20illustration%20%28Vector%29.svg"}, 
    "mwID": {"type": "literal", "value": "Measure"}, 
    "itemLabel": {"xml:lang": "en", "type": "literal", "value": "measure"}, 
    "itemDescription": {"xml:lang": "en", "type": "literal", "value": "function assigning numbers to some subsets of a set, which could be seen as a generalization of length, area, volume and integral"}, 
    "eomID": {"type": "literal", "value": "measure"}, 
    "pwID": {"type": "literal", "value": "Definition:Measure_(Measure_Theory)"}
}
```

## WD query examples

### Query example from the paper

```
SELECT DISTINCT
  ?item ?label ?desc ?image ?wp_en ?nlab ?mw ?pw ?eom
  (GROUP_CONCAT(DISTINCT ?alt; separator=", ") AS ?aliases)
WHERE {
  # Property path: instances of a topic
  # studied by mathematics
  ?item  wdt:P31   ?topic .
  ?topic wdt:P2579 wd:Q395 .
  # External identifiers (optional)
  OPTIONAL { ?item wdt:P4215 ?nlab . }
  OPTIONAL { ?item wdt:P2812 ?mw   . }
  OPTIONAL { ?item wdt:P6781 ?pw   . }
  OPTIONAL { ?item wdt:P7554 ?eom  . }
  # Image and Wikipedia article (optional)
  OPTIONAL { ?item wdt:P18 ?image . }
  OPTIONAL {
    ?wp_en rdf:type schema:Article ;
           schema:isPartOf
             <https://en.wikipedia.org/> ;
           schema:about ?item .
  }
  # Aliases
  OPTIONAL {
    ?item skos:altLabel ?alt .
    FILTER (lang(?alt) = "en")
  }
  # Exclusions
  FILTER NOT EXISTS {
    VALUES ?excludedType {
      wd:Q21199 wd:Q28920044
      wd:Q6256  wd:Q714737
    }
    ?item wdt:P31 ?excludedType .
  }
  FILTER NOT EXISTS { ?item wdt:P31 wd:Q5 . }
  SERVICE wikibase:label {
    bd:serviceParam wikibase:language "en" .
  }
}
GROUP BY ?item ?label ?desc ?image ?wp_en ?nlab ?mw ?pw ?eom
ORDER BY ?item
LIMIT 1000 OFFSET 0
```

### Other examples

```
  ?item ?image
  ?item_EN ?item_desc_EN
  ?item_NL ?item_desc_NL
  ?item_SI ?item_desc_SI
  ?mathworldID ?encyclopediaofmathematicsID ?nlabID ?proofwikiID
WHERE {
  # anything part of a topic that is studied by mathmatics!
  ?item wdt:P31 ?topic .
  ?topic wdt:P2579 wd:Q395 .
  OPTIONAL
  { ?item wdt:P18 ?image . }
  OPTIONAL
  { ?item wdt:P2812 ?mathworldID . }
  OPTIONAL
  { ?item wdt:7554 ?encyclopediaofmathematicsID . }
  OPTIONAL
  { ?item wdt:4215 ?nlabID . }
  OPTIONAL
  { ?item wdt:6781 ?proofwikiID . }
  
  # except for natural numbers
  filter(?topic != wd:Q21199) .
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en".
    ?item rdfs:label ?item_EN.
    ?item schema:description ?item_desc_EN.
  }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "nl".
    ?item rdfs:label ?item_NL.
    ?item schema:description ?item_desc_NL.
  }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "si".
    ?item rdfs:label ?item_SI.
    ?item schema:description ?item_desc_SI.
  }
}
```

```
SELECT ?art WHERE {
  # an article in the english wikipedia with a corresponding wikidata entry
  ?art rdf:type schema:Article;
       schema:isPartOf <https://en.wikipedia.org/>;
       schema:about ?entry .

  # anything part of a topic that is studied by mathmatics!
  ?entry wdt:P31 ?topic .
  ?topic wdt:P2579 wd:Q395 .

  # except for natural numbers
  filter(?topic != wd:Q21199) .
}
```

```
SELECT ?itemLabel ?descriptionLabel ?areaLabel ?mathworld
WHERE
{
  BIND(wd:Q11518 AS ?item)
  ?item schema:description ?description.
  ?item wdt:P361 ?area.
  ?item wdt:P2812 ?mathworld.
#  wdt:P2812 wdt:1630 ?mathworld_formatter
  FILTER(LANG(?description) = "en")
  SERVICE wikibase:label { bd:serviceParam wikibase:language "[AUTO_LANGUAGE]". }
}
```
