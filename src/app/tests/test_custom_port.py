from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.urls import reverse

from app.forms import GameForm
from app.media_details_views import _get_manga_volume_context
from app.models import (
    Game,
    GameCategoryChoices,
    Item,
    Manga,
    MangaVolume,
    MediaTypes,
    Sources,
    Status,
)


class FloppyPortTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="port",
            password="12345",
        )
        self.client.login(username="port", password="12345")

    def test_media_list_defaults_are_completed_end_date(self):
        self.assertEqual(self.user.movie_sort, "end_date")
        self.assertEqual(self.user.movie_status, "Completed")
        self.assertEqual(self.user.manga_sort, "end_date")
        self.assertEqual(self.user.manga_status, "Completed")

    def test_game_endless_category(self):
        form = GameForm(
            data={
                "media_id": "1",
                "source": Sources.IGDB.value,
                "media_type": MediaTypes.GAME.value,
                "status": Status.IN_PROGRESS.value,
                "progress": "10",
                "category": GameCategoryChoices.ENDLESS,
            },
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["category"], "endless")
        game = Game(category=GameCategoryChoices.ENDLESS)
        self.assertTrue(game.is_endless)

    @patch("app.media_details_views.manga_volumes.get_edition_cover_images")
    @patch("app.media_details_views.manga_volumes.get_manga_editions")
    def test_manga_volume_context_prioritizes_owned_edition(
        self,
        mock_editions,
        mock_covers,
    ):
        item = Item.objects.create(
            media_id="manga-1",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MANGA.value,
            library_media_type=MediaTypes.MANGA.value,
            title="Berserk",
            image="https://example.com/berserk.jpg",
        )
        manga = Manga.objects.create(
            item=item,
            user=self.user,
            status=Status.PLANNING.value,
        )
        MangaVolume.objects.create(
            manga=manga,
            edition="ed-a",
            edition_label="Edition A",
            number=1,
            title="Berserk 1",
            physical_owned=True,
        )
        MangaVolume.objects.create(
            manga=manga,
            edition="ed-b",
            edition_label="Edition B",
            number=1,
            title="Berserk 1 B",
            physical_owned=True,
        )
        MangaVolume.objects.create(
            manga=manga,
            edition="ed-b",
            edition_label="Edition B",
            number=2,
            title="Berserk 2 B",
            physical_owned=True,
        )
        mock_editions.return_value = [
            {
                "id": "ed-a",
                "label": "Edition A",
                "publisher": "Norma Editorial",
                "volumes": [
                    {"number": 1, "title": "Berserk 1", "image": ""},
                ],
            },
            {
                "id": "ed-b",
                "label": "Edition B",
                "publisher": "Norma Editorial",
                "volumes": [
                    {"number": 1, "title": "Berserk 1 B", "image": ""},
                    {"number": 2, "title": "Berserk 2 B", "image": ""},
                ],
            },
        ]
        mock_covers.return_value = {1: "https://example.com/vol1.jpg"}
        request = RequestFactory().get("/")
        request.user = self.user
        context = _get_manga_volume_context(
            request,
            manga,
            {"title": "Berserk", "image": "https://example.com/berserk.jpg"},
        )
        self.assertEqual(context["manga_selected_edition"]["id"], "ed-b")
        self.assertEqual(len(context["manga_owned_editions"]), 2)

    def test_manga_volume_toggle_and_image_override(self):
        response = self.client.post(
            reverse("toggle_manga_volume") + "?next=/",
            {
                "edition": "ed-a",
                "edition_label": "Edition A",
                "number": "2",
                "title": "Berserk 2",
                "image": "https://example.com/2.jpg",
                "publisher": "Norma Editorial",
                "media_id": "manga-1",
                "source": Sources.MANUAL.value,
                "media_title": "Berserk",
                "media_image": "https://example.com/berserk.jpg",
                "physical_owned": "1",
            },
        )
        self.assertEqual(response.status_code, 302)
        volume = MangaVolume.objects.get(
            manga__user=self.user,
            edition="ed-a",
            number=2,
        )
        self.assertTrue(volume.physical_owned)
        response = self.client.post(
            reverse("update_manga_volume_image") + "?next=/",
            {
                "edition": "ed-a",
                "number": "2",
                "media_id": "manga-1",
                "source": Sources.MANUAL.value,
                "image_url": "https://cdn.example/custom2.jpg",
            },
        )
        self.assertEqual(response.status_code, 302)
        volume.refresh_from_db()
        self.assertEqual(volume.image_override, "https://cdn.example/custom2.jpg")
