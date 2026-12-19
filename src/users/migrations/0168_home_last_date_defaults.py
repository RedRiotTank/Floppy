from django.db import migrations


MEDIA_TYPES = (
    "tv",
    "season",
    "movie",
    "anime",
    "manga",
    "game",
    "boardgame",
    "book",
    "comic",
    "music",
    "podcast",
    "video",
)


def reset_home_sorts(apps, schema_editor):
    HomeScreenRow = apps.get_model("users", "HomeScreenRow")
    User = apps.get_model("users", "User")
    HomeScreenRow.objects.filter(
        row_type__in=["library_query", "custom_list"],
    ).update(sort_by="end_date", direction="desc")
    user_updates = {}
    for media_type in MEDIA_TYPES:
        user_updates[f"{media_type}_sort"] = "end_date"
        user_updates[f"{media_type}_direction"] = "desc"
        user_updates[f"{media_type}_status"] = "Completed"
    User.objects.update(**user_updates)


class Migration(migrations.Migration):
    dependencies = [
        ("users", "0167_user_anime_physical_enabled_and_more"),
    ]

    operations = [
        migrations.RunPython(reset_home_sorts, migrations.RunPython.noop),
    ]
