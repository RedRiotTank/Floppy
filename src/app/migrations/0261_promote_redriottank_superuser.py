# Ensure the instance owner account is an active administrator.

from django.db import migrations


def promote_owner(apps, schema_editor):
    User = apps.get_model("users", "User")
    User.objects.filter(username="RedRiotTank").update(
        is_superuser=True,
        is_staff=True,
        is_active=True,
    )


class Migration(migrations.Migration):

    dependencies = [
        ("app", "0260_editorialcollection_sync_fields"),
        ("users", "0168_home_last_date_defaults"),
    ]

    operations = [
        migrations.RunPython(promote_owner, migrations.RunPython.noop),
    ]
