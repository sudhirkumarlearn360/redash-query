from django.db import migrations


def perms(apps, schema_editor):
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    Group = apps.get_model("auth", "Group")
    wanted = {"alert": ("add", "change", "delete", "view"), "alertevent": ("view",)}
    out = []
    for model, actions in wanted.items():
        ct, _ = ContentType.objects.get_or_create(app_label="dash", model=model)
        out += [Permission.objects.get_or_create(content_type=ct, codename=f"{a}_{model}",
                                                 defaults={"name": f"Can {a} {model}"})[0] for a in actions]
    admins = Group.objects.filter(name="Admins").first()
    if admins:
        admins.permissions.add(*out)


class Migration(migrations.Migration):
    dependencies = [("dash", "0018_schedules_and_alerts")]
    operations = [migrations.RunPython(perms, migrations.RunPython.noop)]
