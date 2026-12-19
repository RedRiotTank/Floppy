"""Confirmation prompt for marking earlier entries along with a later one."""

import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.models import (
    Comic,
    ComicIssueOwnership,
    EditorialCollection,
    EditorialCollectionIssue,
    Episode,
    Item,
    Manga,
    MangaVolume,
    MediaTypes,
    Season,
    Sources,
    Status,
    TV,
)
from app.services import editorial_collections, previous_entries


class PreviousEntriesTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="previous-user",
            password="test-pass-123",
        )
        self.client.force_login(self.user)

    def _preview(self, endpoint, data):
        response = self.client.post(
            reverse("previous_entries_preview"),
            {"endpoint": endpoint, **data},
        )
        self.assertEqual(response.status_code, 200)
        return response.json()

    def _make_season(self, watched_numbers=()):
        tv_item = Item.objects.create(
            media_id="show-1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.TV.value,
            title="Show",
        )
        tv = TV.objects.create(
            item=tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        season_item = Item.objects.create(
            media_id="show-1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.SEASON.value,
            library_media_type=MediaTypes.SEASON.value,
            season_number=1,
            title="Season 1",
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=tv,
            status=Status.IN_PROGRESS.value,
        )
        episode_items = {}
        for number in range(1, 5):
            item = Item.objects.create(
                media_id="show-1",
                source=Sources.MANUAL.value,
                media_type=MediaTypes.EPISODE.value,
                season_number=1,
                episode_number=number,
                title=f"Episode {number}",
            )
            episode_items[number] = item
            if number in watched_numbers:
                Episode.objects.create(
                    related_season=season,
                    item=item,
                    end_date=timezone.now() - timedelta(days=1),
                    status=Status.COMPLETED.value,
                )
        return season, episode_items

    def test_episode_preview_and_mark_previous(self):
        season, episode_items = self._make_season(watched_numbers=(1,))
        data = {
            "media_id": "show-1",
            "source": Sources.MANUAL.value,
            "season_number": "1",
            "episode_number": "3",
            "action": "watch",
            "library_media_type": MediaTypes.SEASON.value,
        }
        preview = self._preview(reverse("episode_toggle"), data)
        self.assertTrue(preview["needs_prompt"])
        self.assertEqual(preview["count"], 1)
        self.assertIn("earlier episode is missing", preview["message"])
        self.assertNotIn("¿", preview["message"])

        def item_for(self, number, *args, **kwargs):
            return episode_items[int(number)]

        with patch.object(Season, "get_episode_item", item_for):
            marked = previous_entries.mark_previous_episodes(season, 3)
        self.assertEqual(marked, 1)
        self.assertTrue(
            Episode.objects.filter(
                related_season=season,
                item=episode_items[2],
                status=Status.COMPLETED.value,
            ).exists(),
        )
        self.assertFalse(
            Episode.objects.filter(
                related_season=season,
                item=episode_items[3],
            ).exists(),
        )

    def test_episode_preview_is_quiet_for_unwatch_or_complete_earlier(self):
        self._make_season(watched_numbers=(1, 2, 3))
        base = {
            "media_id": "show-1",
            "source": Sources.MANUAL.value,
            "season_number": "1",
            "episode_number": "4",
            "action": "watch",
        }
        self.assertFalse(self._preview(reverse("episode_toggle"), base)["needs_prompt"])
        self.assertFalse(
            self._preview(
                reverse("episode_toggle"),
                {**base, "action": "unwatch"},
            )["needs_prompt"],
        )
        self.assertFalse(
            self._preview(
                reverse("episode_save"),
                {**base, "instance_id": "42"},
            )["needs_prompt"],
        )

    def test_manga_volume_preview_and_all_choice_marks_previous(self):
        item = Item.objects.create(
            media_id="berserk-1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MANGA.value,
            library_media_type=MediaTypes.MANGA.value,
            title="Berserk",
        )
        manga = Manga.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        MangaVolume.objects.create(
            manga=manga,
            edition="ed-1",
            edition_label="Edición 1",
            number=2,
            title="Berserk 2",
            physical_owned=True,
        )
        editions = [
            {
                "id": "ed-1",
                "label": "Edición 1",
                "volumes": [
                    {"number": number, "title": f"Berserk {number}", "image": ""}
                    for number in range(1, 5)
                ],
            },
        ]
        payload = {
            "edition": "ed-1",
            "edition_label": "Edición 1",
            "edition_total": "4",
            "number": "4",
            "title": "Berserk 4",
            "image": "",
            "publisher": "Panini",
            "isbn": "",
            "media_id": "berserk-1",
            "source": Sources.MANUAL.value,
            "media_title": "Berserk",
            "media_image": "",
            "physical_owned": "1",
        }
        preview = self._preview(reverse("toggle_manga_volume"), payload)
        self.assertTrue(preview["needs_prompt"])
        self.assertEqual(preview["count"], 2)

        with patch(
            "app.manga_volumes.get_manga_editions",
            return_value=editions,
        ):
            response = self.client.post(
                reverse("toggle_manga_volume") + "?next=/",
                {**payload, "previous_choice": previous_entries.CHOICE_ALL},
            )
        self.assertEqual(response.status_code, 302)
        owned = set(
            MangaVolume.objects.filter(
                manga=manga,
                edition="ed-1",
                physical_owned=True,
            ).values_list("number", flat=True)
        )
        self.assertEqual(owned, {1, 2, 3, 4})
        manga.refresh_from_db()
        self.assertEqual(manga.physical_owned_count, 4)
        self.assertEqual(manga.physical_total_count, 4)

    def test_manga_volume_only_choice_leaves_previous_missing(self):
        item = Item.objects.create(
            media_id="berserk-2",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MANGA.value,
            library_media_type=MediaTypes.MANGA.value,
            title="Berserk",
        )
        manga = Manga.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        payload = {
            "edition": "ed-1",
            "edition_label": "Edición 1",
            "edition_total": "3",
            "number": "3",
            "title": "Berserk 3",
            "image": "",
            "publisher": "Panini",
            "isbn": "",
            "media_id": "berserk-2",
            "source": Sources.MANUAL.value,
            "media_title": "Berserk",
            "media_image": "",
            "physical_owned": "1",
            "previous_choice": previous_entries.CHOICE_ONLY,
        }
        with patch("app.manga_volumes.get_manga_editions", return_value=[]):
            response = self.client.post(
                reverse("toggle_manga_volume") + "?next=/",
                payload,
            )
        self.assertEqual(response.status_code, 302)
        owned = set(
            MangaVolume.objects.filter(
                manga=manga,
                edition="ed-1",
                physical_owned=True,
            ).values_list("number", flat=True)
        )
        self.assertEqual(owned, {3})

    def test_collection_issue_preview_and_all_choice_marks_previous(self):
        collection = EditorialCollection.objects.create(
            title="Colección",
            publisher="Panini",
            source="manual",
        )
        item = editorial_collections.ensure_collection_item(collection)
        issues = [
            EditorialCollectionIssue.objects.create(
                collection=collection,
                number=str(number),
                title=f"Tomo {number}",
            )
            for number in range(1, 4)
        ]
        target = issues[-1]
        payload = {
            "media_id": item.media_id,
            "source": Sources.MANUAL.value,
            "media_title": collection.title,
            "media_image": "",
            "issue_media_id": target.ownership_key,
            "issue_number": target.number,
            "title": target.title,
            "image": "",
            "collection_issue_id": str(target.pk),
            "total_count": "3",
            "physical_owned": "1",
        }
        preview = self._preview(reverse("toggle_comic_issue_ownership"), payload)
        self.assertTrue(preview["needs_prompt"])
        self.assertEqual(preview["count"], 2)
        self.assertEqual(preview["target_label"], "Issue #3")
        self.assertTrue(preview["confirm_label"].startswith("Yes, mark 2 earlier issues"))

        response = self.client.post(
            reverse("toggle_comic_issue_ownership") + "?next=/",
            {**payload, "previous_choice": previous_entries.CHOICE_ALL},
        )
        self.assertEqual(response.status_code, 302)
        owned = set(
            ComicIssueOwnership.objects.filter(
                user=self.user,
                collection_issue__collection=collection,
                physical_owned=True,
            ).values_list("collection_issue__number", flat=True)
        )
        self.assertEqual(owned, {"1", "2", "3"})

    def test_preview_requires_login_and_ignores_unowned_toggle(self):
        self.client.logout()
        response = self.client.post(
            reverse("previous_entries_preview"),
            {"endpoint": "/toggle_manga_volume", "number": "3"},
        )
        self.assertEqual(response.status_code, 302)

        self.client.force_login(self.user)
        payload = self._preview(
            reverse("toggle_manga_volume"),
            {"physical_owned": "0", "number": "3", "edition": "x"},
        )
        self.assertFalse(payload["needs_prompt"])
