"""Create the Viewers / Analysts / Approvers groups and approve existing queries
(grandfathered) so the dashboard keeps working after the upgrade."""
import hashlib

from django.db import migrations

ROLES = {
    "Viewers": [],
    "Analysts": ["run_adhoc", "use_ai", "add_query", "change_query", "delete_query"],
    "Approvers": ["run_adhoc", "use_ai", "add_query", "change_query", "delete_query", "approve_query"],
}


PERMISSION_NAMES = {
    "add_query": "Can add query", "change_query": "Can change query", "delete_query": "Can delete query",
    "run_adhoc": "Can run SQL in the editor", "approve_query": "Can approve queries", "use_ai": "Can use AI analysis",
}


def forwards(apps, schema_editor):
    # Permissions are normally created after migrate (post_migrate); create them now so
    # the groups can be filled on a fresh database too.
    ContentType = apps.get_model("contenttypes", "ContentType")
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")
    ct, _ = ContentType.objects.get_or_create(app_label="dash", model="query")
    perms = {code: Permission.objects.get_or_create(content_type=ct, codename=code, defaults={"name": name})[0]
             for code, name in PERMISSION_NAMES.items()}
    for name, codenames in ROLES.items():
        group, _ = Group.objects.get_or_create(name=name)
        group.permissions.set([perms[c] for c in codenames])

    Query = apps.get_model("dash", "Query")
    QueryReview = apps.get_model("dash", "QueryReview")
    for q in Query.objects.all():
        q.status = "approved"
        q.approved_hash = hashlib.sha256(f"{q.database or ''}\n{(q.sql or '').strip()}".encode()).hexdigest()
        q.save(update_fields=["status", "approved_hash"])
        QueryReview.objects.create(query=q, action="grandfathered", sql_hash=q.approved_hash,
                                   note="Existed before approvals were introduced.")


def backwards(apps, schema_editor):
    apps.get_model("auth", "Group").objects.filter(name__in=ROLES).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("dash", "0004_approvals_and_analysis"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]
    operations = [migrations.RunPython(forwards, backwards)]
