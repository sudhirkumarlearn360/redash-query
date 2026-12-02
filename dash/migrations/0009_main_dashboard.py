"""Move the old single dashboard (queries with on_dashboard=True) onto a published
"Main dashboard", so nothing disappears after the upgrade."""
from django.db import migrations


def forwards(apps, schema_editor):
    Query = apps.get_model("dash", "Query")
    Dashboard = apps.get_model("dash", "Dashboard")
    Widget = apps.get_model("dash", "Widget")
    User = apps.get_model("auth", "User")
    queries = list(Query.objects.filter(on_dashboard=True).order_by("position", "id"))
    if not queries:
        return
    owner = User.objects.filter(is_superuser=True).order_by("id").first()
    board = Dashboard.objects.create(name="Main dashboard", owner=owner, published=True)
    for i, q in enumerate(queries):
        Widget.objects.create(dashboard=board, query=q, width=3, position=i)


class Migration(migrations.Migration):
    dependencies = [("dash", "0008_dashboards")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
