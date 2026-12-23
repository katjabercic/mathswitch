from django.db import migrations

# Fuzzy concept search (ConceptQuerySet.search) is Postgres-only, so the
# pg_trgm extension and its index are created only there; on other backends
# this migration is a no-op.


def create_trigram_index(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    schema_editor.execute(
        "CREATE INDEX IF NOT EXISTS concept_normal_name_trgm "
        "ON concepts_concept USING gin (normal_name gin_trgm_ops)"
    )


def drop_trigram_index(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute("DROP INDEX IF EXISTS concept_normal_name_trgm")


class Migration(migrations.Migration):

    dependencies = [
        ("concepts", "0024_alter_item_source"),
    ]

    operations = [
        migrations.RunPython(create_trigram_index, drop_trigram_index),
    ]
