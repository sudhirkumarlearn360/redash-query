"""Approvals made before approved_level existed: record the level they were approved at (their
latest health level), or 'unestimated' (covers everything, as before) when none was recorded."""
from django.db import migrations

RANK = ["fast", "moderate", "slow", "choke", "unestimated"]


def fill(apps, schema_editor):
    Query = apps.get_model("dash", "Query")
    for q in Query.objects.filter(status="approved", approved_level="").only("pk", "health_level"):
        level = q.health_level if q.health_level in RANK else "unestimated"
        Query.objects.filter(pk=q.pk).update(approved_level=level)


class Migration(migrations.Migration):
    dependencies = [("dash", "0022_approved_level")]
    operations = [migrations.RunPython(fill, migrations.RunPython.noop)]
