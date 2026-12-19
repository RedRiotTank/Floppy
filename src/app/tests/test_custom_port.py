from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase
from django.urls import reverse

from app.forms import BookForm, GameForm
from app.media_details_views import _get_manga_volume_context
from app.models import (
    Book,
    Game,
    GameCategoryChoices,
    Item,
    Comic,
    ComicIssue,
    ComicIssueOwnership,
    Manga,
    MangaVolume,
    MediaTypes,
    Sources,
    Status,
)
from users.appearance import default_detail_layouts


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

    def test_manga_volumes_section_is_in_media_layout(self):
        self.assertIn("volumes", default_detail_layouts()["media"]["content"])

    def test_sidebar_logo_links_home(self):
        self.user.book_physical_enabled = True
        self.user.save(update_fields=["book_physical_enabled"])
        response = self.client.get(reverse("home"))
        self.assertContains(response, f'href="{reverse("home")}"')

    def test_physical_ownership_defaults_and_book_toggle(self):
        self.assertFalse(self.user.is_physical_tracking_enabled(MediaTypes.MANGA.value))
        self.assertFalse(self.user.is_physical_tracking_enabled(MediaTypes.BOOK.value))
        self.user.book_physical_enabled = True
        self.user.save(update_fields=["book_physical_enabled"])
        self.assertTrue(self.user.is_physical_tracking_enabled(MediaTypes.BOOK.value))

        item = Item.objects.create(
            media_id="book-physical",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.BOOK.value,
            library_media_type=MediaTypes.BOOK.value,
            title="Physical Book",
            image="https://example.com/book.jpg",
        )
        book = Book.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
        )
        form = BookForm(
            {"media_type": MediaTypes.BOOK.value, "source": Sources.MANUAL.value, "media_id": "book-physical"},
            instance=book,
            user=self.user,
        )
        self.assertIn("physical_owned", form.fields)
        response = self.client.post(
            reverse("update_physical_ownership", args=[MediaTypes.BOOK.value, book.id]),
            {"physical_owned": "1"},
        )
        self.assertEqual(response.status_code, 302)
        book.refresh_from_db()
        self.assertTrue(book.physical_owned)
        self.user.book_physical_enabled = False
        self.user.save(update_fields=["book_physical_enabled"])
        response = self.client.post(
            reverse("update_physical_ownership", args=[MediaTypes.BOOK.value, book.id]),
            {"physical_owned": "0"},
        )
        self.assertEqual(response.status_code, 400)
        book.refresh_from_db()
        self.assertTrue(book.physical_owned)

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
        manga.refresh_from_db()
        self.assertEqual(manga.physical_owned_count, 2)
        self.assertEqual(manga.physical_total_count, 2)
        self.assertEqual(context["physical_state"], "complete")

    def test_comic_issue_ownership_rolls_up_to_volume_status(self):
        self.user.comic_physical_enabled = True
        self.user.save(update_fields=["comic_physical_enabled"])
        comic_item = Item.objects.create(
            media_id="30861",
            source=Sources.COMICVINE.value,
            media_type=MediaTypes.COMIC.value,
            library_media_type=MediaTypes.COMIC.value,
            title="Daredevil Omnibus",
            image="https://example.com/comic.jpg",
        )
        comic = Comic.objects.create(
            item=comic_item,
            user=self.user,
            status=Status.COMPLETED.value,
            physical_owned_count=0,
            physical_total_count=2,
        )
        issue1_item = Item.objects.create(
            media_id="190635",
            source=Sources.COMICVINE.value,
            media_type=MediaTypes.COMIC_ISSUE.value,
            library_media_type=MediaTypes.COMIC_ISSUE.value,
            title="Daredevil Omnibus #1: Volume One",
            image="https://example.com/issue1.jpg",
        )
        issue1 = ComicIssue.objects.create(
            item=issue1_item,
            user=self.user,
            status=Status.COMPLETED.value,
        )
        base = {
            "media_id": "30861",
            "source": Sources.COMICVINE.value,
            "media_title": "Daredevil Omnibus",
            "media_image": "https://example.com/comic.jpg",
            "issue_number": "1",
            "title": "Volume One",
            "image": "https://example.com/issue1.jpg",
            "issue_media_id": "190635",
        }
        response = self.client.post(
            reverse("toggle_comic_issue_ownership") + "?next=/",
            {**base, "physical_owned": "1"},
        )
        self.assertEqual(response.status_code, 302)
        comic.refresh_from_db()
        issue1.refresh_from_db()
        self.assertTrue(issue1.physical_owned)
        self.assertEqual(comic.physical_owned_count, 1)
        self.assertFalse(comic.physical_owned)
        self.assertTrue(
            ComicIssueOwnership.objects.filter(
                user=self.user,
                comic_item=comic_item,
                issue_media_id="190635",
                physical_owned=True,
            ).exists()
        )
        response = self.client.post(
            reverse("toggle_comic_issue_ownership") + "?next=/",
            {
                **base,
                "issue_media_id": "294025",
                "issue_number": "2",
                "title": "Volume Two",
                "image": "https://example.com/issue2.jpg",
                "physical_owned": "1",
            },
        )
        self.assertEqual(response.status_code, 302)
        comic.refresh_from_db()
        self.assertEqual(comic.physical_owned_count, 2)
        self.assertTrue(comic.physical_owned)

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

    def test_manga_volumes_render_portrait_cards_with_ownership_only(self):
        request = RequestFactory().get("/details/manual/manga/manga-1/berserk/")
        request.user = self.user
        volume = {
            "number": 1,
            "title": "Berserk 1",
            "publisher": "Norma Editorial",
            "isbn": "9788491670155",
            "base_image": "https://example.com/1.jpg",
            "custom_image": "",
            "image": "https://example.com/1.jpg",
            "owned": True,
        }
        edition = {
            "id": "ed-a",
            "label": "Edition A",
            "volumes": [volume],
            "owned_count": 1,
            "volume_count": 1,
            "missing_count": 0,
        }
        html = render_to_string(
            "app/components/manga_volumes.html",
            {
                "request": request,
                "user": self.user,
                "media": {
                    "media_id": "manga-1",
                    "source": Sources.MANUAL.value,
                    "title": "Berserk",
                    "image": "https://example.com/berserk.jpg",
                },
                "manga_selected_edition": edition,
                "manga_volume_editions": [edition],
                "manga_owned_editions": [edition],
            },
            request=request,
        )
        self.assertIn("aspect-2/3", html)
        self.assertIn("On shelf", html)
        self.assertIn("ISBN 9788491670155", html)
        self.assertIn(reverse("toggle_manga_volume"), html)
        self.assertIn(reverse("update_manga_volume_image"), html)
        self.assertIn("Physical collection", html)
        self.assertIn("ownershipFilter", html)
        self.assertIn("Filter by physical ownership", html)
        self.assertIn("ownershipFilter === 'missing'", html)
        self.assertNotIn("track_manga_volume", html)
        self.assertNotIn("manga-volume-track-modal", html)
        self.assertNotIn("Track volume", html)
        self.assertNotIn('title="Rating"', html)

    def test_physical_ownership_badge_uses_physical_label(self):
        item = Item.objects.create(
            media_id="manga-physical-label",
            source=Sources.MANUAL.value,
            media_type=MediaTypes.MANGA.value,
            library_media_type=MediaTypes.MANGA.value,
            title="Berserk",
            image="https://example.com/berserk.jpg",
        )
        manga = Manga.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        html = render_to_string(
            "app/components/detail_physical_ownership.html",
            {
                "current_instance": manga,
                "media_type": MediaTypes.MANGA.value,
                "physical_owned_count": 2,
                "physical_total_count": 2,
                "physical_state": "complete",
                "user": self.user,
            },
        )
        self.assertIn("Physical complete", html)
        self.assertNotIn(">Completed<", html)


    def test_manga_volume_toggle_htmx_returns_card_and_chart(self):
        response = self.client.post(
            reverse("toggle_manga_volume") + "?next=/",
            {
                "edition": "ed-a",
                "edition_label": "Edition A",
                "edition_total": "2",
                "number": "1",
                "title": "Berserk 1",
                "image": "https://example.com/1.jpg",
                "publisher": "Norma Editorial",
                "media_id": "manga-htmx",
                "source": Sources.MANUAL.value,
                "media_title": "Berserk",
                "media_image": "https://example.com/berserk.jpg",
                "physical_owned": "1",
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("data-volume-card", html)
        self.assertIn("ownership-chart", html)
        self.assertIn('hx-swap-oob="outerHTML"', html)
        self.assertIn("On shelf", html)
        self.assertIn("Physical in progress", html)
        volume = MangaVolume.objects.get(
            manga__user=self.user,
            edition="ed-a",
            number=1,
        )
        self.assertTrue(volume.physical_owned)
        manga = volume.manga
        self.assertEqual(manga.physical_owned_count, 1)
        self.assertEqual(manga.physical_total_count, 2)

    def test_comic_issue_toggle_htmx_returns_card_and_chart(self):
        self.user.comic_physical_enabled = True
        self.user.save(update_fields=["comic_physical_enabled"])
        comic_item = Item.objects.create(
            media_id="comic-htmx",
            source=Sources.COMICVINE.value,
            media_type=MediaTypes.COMIC.value,
            library_media_type=MediaTypes.COMIC.value,
            title="Daredevil Omnibus",
            image="https://example.com/comic.jpg",
        )
        comic = Comic.objects.create(
            item=comic_item,
            user=self.user,
            status=Status.COMPLETED.value,
            physical_owned_count=0,
            physical_total_count=2,
        )
        response = self.client.post(
            reverse("toggle_comic_issue_ownership") + "?next=/",
            {
                "media_id": "comic-htmx",
                "source": Sources.COMICVINE.value,
                "media_title": "Daredevil Omnibus",
                "media_image": "https://example.com/comic.jpg",
                "issue_media_id": "190635",
                "issue_number": "1",
                "title": "Volume One",
                "image": "https://example.com/issue1.jpg",
                "cover_date": "2024-01-01",
                "total_count": "2",
                "physical_owned": "1",
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("data-volume-card", html)
        self.assertIn("ownership-chart", html)
        self.assertIn('hx-swap-oob="outerHTML"', html)
        self.assertIn("On shelf", html)
        self.assertIn("Physical in progress", html)
        comic.refresh_from_db()
        self.assertEqual(comic.physical_owned_count, 1)
        self.assertFalse(comic.physical_owned)


    def test_comic_save_enforces_max_and_derives_reading_status(self):
        item = Item.objects.create(
            media_id="comic-save-progress",
            source=Sources.COMICVINE.value,
            media_type=MediaTypes.COMIC.value,
            title="Daredevil",
            image="https://example.com/comic.jpg",
        )
        comic = Comic.objects.create(
            item=item,
            user=self.user,
            status=Status.PLANNING.value,
            progress=0,
            physical_total_count=2,
        )
        base = {
            "instance_id": str(comic.id),
            "media_id": item.media_id,
            "source": item.source,
            "media_type": MediaTypes.COMIC.value,
        }
        self.client.post(
            reverse("media_save") + "?next=/",
            {**base, "progress": "3", "status": Status.PLANNING.value},
        )
        comic.refresh_from_db()
        self.assertEqual(comic.progress, 0)
        self.assertEqual(comic.status, Status.PLANNING.value)

        self.client.post(
            reverse("media_save") + "?next=/",
            {**base, "progress": "1", "status": Status.PLANNING.value},
        )
        comic.refresh_from_db()
        self.assertEqual(comic.progress, 1)
        self.assertEqual(comic.status, Status.IN_PROGRESS.value)

        with patch(
            "app.models.media.providers.services.get_media_metadata",
            return_value={"max_progress": 2},
        ):
            self.client.post(
                reverse("media_save") + "?next=/",
                {**base, "progress": "2", "status": Status.IN_PROGRESS.value},
            )
        comic.refresh_from_db()
        self.assertEqual(comic.progress, 2)
        self.assertEqual(comic.status, Status.COMPLETED.value)
        self.assertIsNotNone(comic.end_date)
