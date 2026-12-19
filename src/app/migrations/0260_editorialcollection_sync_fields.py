# Track refreshes of ongoing editorial collections.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("app", "0259_add_editorial_collection_layout_section"),
    ]

    operations = [
        migrations.AddField(
            model_name="editorialcollection",
            name="last_synced_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="editorialcollection",
            name="sync_enabled",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="editorialcollection",
            name="sync_error",
            field=models.TextField(blank=True, default=""),
        ),
    ]
