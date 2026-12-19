"""Unified labels, section defaults, Home ordering/titles and progress statuses."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from app.forms import BookForm, MangaForm
from app.models import (
    Book,
    Comic,
    Item,
    Manga,
    MediaTypes,
    Movie,
    Sources,
    Status,
)
from app.templatetags import app_tags
from users import home_screen
from users.models import HomeScreenRow, HomeScreenRowTypeChoices


class SectionDefaultFiltersTests(TestCase):
    """Entering a section resets Completed and last-activity ordering."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            "section-defaults",
            password="12345",
        )
        self.client.login(username="section-defaults", password="12345")
        self.user.movie_status = Status.IN_PROGRESS.value
        self.user.movie_sort = "score"
        self.user.movie_direction = "asc"
        self.user.save(
            update_fields=["movie_status", "movie_sort", "movie_direction"],
        )
        item = Item.objects.create(
            media_id="default-movie",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Default Movie",
        )
        Movie.objects.create(
            item=item,
            user=self.user,
            status=Status.COMPLETED.value,
            end_date=timezone.now() - timedelta(days=1),
        )

    def test_fresh_entry_uses_completed_and_last_date(self):
        response = self.client.get(reverse("medialist", args=["movie"]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["current_status"], [Status.COMPLETED.value])
        self.assertEqual(response.context["current_sort"], "end_date")
        self.assertEqual(response.context["current_direction"], "desc")
        self.assertContains(response, "Last Watched")
        self.user.refresh_from_db()
        self.assertEqual(self.user.movie_status, Status.COMPLETED.value)
        self.assertEqual(self.user.movie_sort, "end_date")

    def test_changed_filters_persist_for_the_visit_then_reset_on_next_entry(self):
        response = self.client.get(
            reverse("medialist", args=["movie"])
            + "?status=In+progress&sort=score",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["current_status"], [Status.IN_PROGRESS.value])
        self.assertEqual(response.context["current_sort"], "score")
        self.user.refresh_from_db()
        self.assertEqual(self.user.movie_status, Status.IN_PROGRESS.value)
        self.assertEqual(self.user.movie_sort, "score")

        response = self.client.get(reverse("medialist", args=["movie"]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["current_status"], [Status.COMPLETED.value])
        self.assertEqual(response.context["current_sort"], "end_date")


class HomeLastDateAndTitleTests(TestCase):
    """Home shelves are ordered by last date and titled by media type."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            "home-last-date",
            password="12345",
        )

    def test_allowed_home_sorts_only_last_date(self):
        for media_type in (
            MediaTypes.GAME.value,
            MediaTypes.BOOK.value,
            MediaTypes.MOVIE.value,
            MediaTypes.TV.value,
            MediaTypes.ANIME.value,
            MediaTypes.MANGA.value,
        ):
            choices = home_screen.get_allowed_sort_choices(
                media_type,
                HomeScreenRowTypeChoices.LIBRARY_QUERY,
            )
            self.assertEqual([choice["value"] for choice in choices], ["end_date"])

    def test_default_rows_use_end_date_for_every_media_type(self):
        rows = home_screen.ensure_home_screen_rows(self.user)
        for row in rows:
            if row.row_type != HomeScreenRowTypeChoices.LIBRARY_QUERY:
                continue
            self.assertEqual(row.sort_by, "end_date")
            self.assertEqual(row.direction, "desc")

    def test_existing_home_rows_are_normalized_to_end_date(self):
        row = HomeScreenRow.objects.create(
            user=self.user,
            media_type=MediaTypes.GAME.value,
            position=0,
            enabled=True,
            row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
            sort_by="recent",
            direction="asc",
            filters={"status": [Status.IN_PROGRESS.value]},
        )
        home_screen.ensure_home_screen_rows(self.user)
        row.refresh_from_db()
        self.assertEqual(row.sort_by, "end_date")
        self.assertEqual(row.direction, "desc")

    def test_library_row_title_shows_media_type_and_filter_detail(self):
        for media_type, expected_label in (
            (MediaTypes.GAME.value, "Games"),
            (MediaTypes.BOOK.value, "Books"),
            (MediaTypes.MANGA.value, "Manga"),
        ):
            row = HomeScreenRow(
                user=self.user,
                media_type=media_type,
                row_type=HomeScreenRowTypeChoices.LIBRARY_QUERY,
                sort_by="end_date",
                direction="desc",
                filters={"status": [Status.IN_PROGRESS.value]},
            )
            title = home_screen.row_title(row, self.user)
            self.assertTrue(title.startswith(expected_label + " • "), title)
            title_main, title_detail = home_screen.home_row_header_title_parts(
                row,
                self.user,
            )
            self.assertEqual(title_main, app_tags.media_type_readable_plural(media_type))
            self.assertIsNotNone(title_detail)


class ReadingProgressAutoStatusTests(TestCase):
    """Reading progress changes derive status for all reading media types."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            "unified-progress",
            password="12345",
        )

    def test_book_progress_sets_in_progress_and_completes_at_max(self):
        item = Item.objects.create(
            media_id="book-auto-status",
            source=Sources.OPENLIBRARY.value,
            media_type=MediaTypes.BOOK.value,
            title="Auto Status Book",
            number_of_pages=100,
        )
        book = Book.objects.create(
            item=item,
            user=self.user,
            status=Status.PLANNING.value,
            progress=0,
        )
        form = BookForm(
            {
                "media_id": item.media_id,
                "source": item.source,
                "media_type": MediaTypes.BOOK.value,
                "status": Status.PLANNING.value,
                "progress": 12,
            },
            instance=book,
            user=self.user,
            max_progress=100,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["status"], Status.IN_PROGRESS.value)
        book = form.save()
        self.assertEqual(book.status, Status.IN_PROGRESS.value)

        form = BookForm(
            {
                "media_id": item.media_id,
                "source": item.source,
                "media_type": MediaTypes.BOOK.value,
                "status": Status.IN_PROGRESS.value,
                "progress": 100,
            },
            instance=book,
            user=self.user,
            max_progress=100,
        )
        self.assertTrue(form.is_valid(), form.errors)
        book = form.save()
        self.assertEqual(book.status, Status.COMPLETED.value)
        self.assertIsNotNone(book.end_date)

    def test_manga_progress_to_max_completes_automatically(self):
        item = Item.objects.create(
            media_id="manga-auto-status",
            source=Sources.MAL.value,
            media_type=MediaTypes.MANGA.value,
            title="Auto Status Manga",
        )
        manga = Manga.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=9,
        )
        form = MangaForm(
            {
                "media_id": item.media_id,
                "source": item.source,
                "media_type": MediaTypes.MANGA.value,
                "status": Status.IN_PROGRESS.value,
                "progress": 10,
            },
            instance=manga,
            user=self.user,
            max_progress=10,
        )
        self.assertTrue(form.is_valid(), form.errors)
        saved = form.save()
        self.assertEqual(saved.status, Status.COMPLETED.value)
        self.assertIsNotNone(saved.end_date)
