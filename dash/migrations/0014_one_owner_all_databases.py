"""The "exactly one Owner" database rule on every supported app database.

0013 added a partial unique index on SQLite and PostgreSQL. MySQL has no partial indexes, but a
functional unique index on (CASE WHEN is_superuser THEN 1 END) does the same: NULLs don't clash,
so only one row can have is_superuser = 1 (MySQL 8.0.13+).
"""
from django.db import migrations

INDEX = "sd_one_owner"


def _exists(connection):
    with connection.cursor() as c:
        if connection.vendor == "mysql":
            c.execute("SELECT COUNT(*) FROM information_schema.statistics "
                      "WHERE table_schema = DATABASE() AND table_name = 'auth_user' AND index_name = %s", [INDEX])
        elif connection.vendor == "sqlite":
            c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'index' AND name = %s", [INDEX])
        elif connection.vendor == "postgresql":
            c.execute("SELECT COUNT(*) FROM pg_indexes WHERE indexname = %s", [INDEX])
        else:
            return True
        return c.fetchone()[0] > 0


def create_one_owner_index(connection):
    if _exists(connection):
        return
    sql = {
        "mysql": f"CREATE UNIQUE INDEX {INDEX} ON auth_user ((CASE WHEN is_superuser = 1 THEN 1 ELSE NULL END))",
        "sqlite": f"CREATE UNIQUE INDEX {INDEX} ON auth_user (is_superuser) WHERE is_superuser = 1",
        "postgresql": f"CREATE UNIQUE INDEX {INDEX} ON auth_user (is_superuser) WHERE is_superuser",
    }.get(connection.vendor)
    if sql:
        with connection.cursor() as c:
            c.execute(sql)


def drop_one_owner_index(connection):
    if not _exists(connection) or connection.vendor not in ("mysql", "sqlite", "postgresql"):
        return
    with connection.cursor() as c:
        c.execute(f"DROP INDEX {INDEX} ON auth_user" if connection.vendor == "mysql" else f"DROP INDEX {INDEX}")


def forwards(apps, schema_editor):
    create_one_owner_index(schema_editor.connection)


def backwards(apps, schema_editor):
    if schema_editor.connection.vendor == "mysql":
        drop_one_owner_index(schema_editor.connection)


class Migration(migrations.Migration):
    dependencies = [("dash", "0013_owner_admin_audit")]
    operations = [migrations.RunPython(forwards, backwards)]
