# Social profiles, follows, showcase picks and per-item privacy.

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("app", "0261_promote_redriottank_superuser"),
        ("users", "0168_home_last_date_defaults"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="avatar",
            field=models.TextField(blank=True, default=""),
        ),
        migrations.AddField(
            model_name="user",
            name="bio",
            field=models.TextField(blank=True, default="", max_length=2000),
        ),
        migrations.AddField(
            model_name="user",
            name="profile_share_token",
            field=models.CharField(blank=True, db_index=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="user",
            name="profile_visibility",
            field=models.CharField(
                choices=[("public", "Public"), ("private", "Private")],
                default="public",
                max_length=10,
            ),
        ),
        migrations.CreateModel(
            name="Follow",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("status", models.CharField(choices=[("pending", "Pending"), ("accepted", "Accepted")], default="pending", max_length=10)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("accepted_at", models.DateTimeField(blank=True, null=True)),
                ("follower", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="following_relations", to=settings.AUTH_USER_MODEL)),
                ("following", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="follower_relations", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "ordering": ["-created_at", "-id"],
                "indexes": [
                    models.Index(fields=["following", "status"], name="users_follo_followi_e1f61e_idx"),
                    models.Index(fields=["follower", "status"], name="users_follo_followe_bab817_idx"),
                ],
                "constraints": [
                    models.UniqueConstraint(fields=("follower", "following"), name="users_follow_unique_pair"),
                ],
            },
        ),
        migrations.CreateModel(
            name="ProfileShowcaseItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("media_type", models.CharField(choices=[("tv", "TV Show"), ("season", "TV Season"), ("episode", "Episode"), ("movie", "Movie"), ("anime", "Anime"), ("manga", "Manga"), ("game", "Game"), ("book", "Book"), ("comic", "Comic"), ("comicissue", "Comic Issue"), ("boardgame", "Board Game"), ("music", "Music"), ("podcast", "Podcast"), ("video", "Video")], max_length=20)),
                ("position", models.PositiveSmallIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("item", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="profile_showcase_entries", to="app.item")),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="profile_showcase_items", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "ordering": ["media_type", "position", "id"],
                "indexes": [
                    models.Index(fields=["user", "media_type", "position"], name="users_profi_user_id_7a6cde_idx"),
                ],
                "constraints": [
                    models.UniqueConstraint(fields=("user", "item"), name="users_profileshowcaseitem_unique_item"),
                    models.UniqueConstraint(fields=("user", "media_type", "position"), name="users_profileshowcaseitem_unique_position"),
                ],
            },
        ),
        migrations.CreateModel(
            name="ItemPrivacy",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("hide_in_library", models.BooleanField(default=False)),
                ("hide_watched", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("item", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="privacy_settings", to="app.item")),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="item_privacy_settings", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "indexes": [
                    models.Index(fields=["user", "item"], name="users_itemp_user_id_2a735a_idx"),
                ],
                "constraints": [
                    models.UniqueConstraint(fields=("user", "item"), name="users_itemprivacy_unique_item"),
                ],
            },
        ),
    ]
