"""Episode quick toggles, unified progress bars and artwork badges."""

import json
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase
from django.urls import reverse

from app.card_surfaces import card_context
from app.media_card_model import card_model
from app.models import (
    TV,
    Anime,
    Comic,
    Episode,
    Game,
    Item,
    Manga,
    MediaTypes,
    Movie,
    Season,
    Sources,
    Status,
)
from app.tests.test_progress_breakdown import BreakdownTestCase, _catalogue, _episode


class SeriesAndCollectionProgressTests(BreakdownTestCase):
    """The show card totals every season while the collection bar mirrors progress."""

    def test_show_progress_card_renders_for_anime_with_series_totals(self):
        season_one = self.season(1)
        season_two = self.season(2)
        self.watch(season_one, 1)
        self.season_one = season_one
        fake = _catalogue(
            s1=[_episode(1), _episode(2)],
            s2=[_episode(1), _episode(2)],
        )
        with patch("app.providers.services.get_media_metadata", side_effect=fake):
            html = render_to_string(
                "app/components/detail_progress_card_slot.html",
                {
                    "media": self.show,
                    "media_type": MediaTypes.ANIME.value,
                    "current_instance": self.tv,
                    "public_view": False,
                },
            )
            chips = render_to_string(
                "app/components/detail_score_chips.html",
                {
                    "media": SimpleNamespace(
                        media_id=self.show.media_id,
                        source=self.show.source,
                        score_count=None,
                    ),
                    "media_type": MediaTypes.ANIME.value,
                    "current_instance": self.tv,
                    "public_view": False,
                    "user": self.user,
                    "user_medias": [self.tv],
                    "MediaTypes": MediaTypes,
                },
            )
        props = json.loads(
            html.split('type="application/json">', 1)[1].split("</script>", 1)[0],
        )
        self.assertEqual(props["card"]["percent"], 25)
        self.assertEqual(props["card"]["progressText"], "1/4 episodes")
        self.assertTrue(props["card"]["caughtUp"] is False)
        self.assertIn("detail-progress-card-slot-anime-", chips)

    def test_season_progress_card_uses_only_that_season(self):
        season_one = self.season(1)
        self.season(2)
        self.watch(season_one, 1)
        fake = _catalogue(
            s1=[_episode(1), _episode(2)],
            s2=[_episode(1), _episode(2)],
        )
        with patch("app.providers.services.get_media_metadata", side_effect=fake):
            html = render_to_string(
                "app/components/detail_progress_card_slot.html",
                {
                    "media": season_one.item,
                    "media_type": MediaTypes.SEASON.value,
                    "current_instance": season_one,
                    "public_view": False,
                },
            )
        props = json.loads(
            html.split('type="application/json">', 1)[1].split("</script>", 1)[0],
        )
        self.assertEqual(props["card"]["percent"], 50)



class FlatProgressCardTests(TestCase):
    """Flat anime, manga and comics use the same card, but only with a known total."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="flat-progress", password="x")

    def render(self, instance, media_type, media=None):
        media_payload = {
            "media_id": instance.item.media_id,
            "source": instance.item.source,
            **(media or {}),
        }
        return render_to_string(
            "app/components/detail_progress_card_slot.html",
            {
                "media": media_payload,
                "media_type": media_type,
                "current_instance": instance,
                "public_view": False,
            },
        )

    def props(self, html):
        self.assertIn('type="application/json"', html)
        return json.loads(
            html.split('type="application/json">', 1)[1].split("</script>", 1)[0],
        )

    def test_flat_anime_card_shows_episode_counts_and_has_no_breakdown_link(self):
        item = Item.objects.create(
            media_id="soul-eater",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="Soul Eater",
            provider_episode_count=51,
        )
        anime = Anime.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=30,
        )
        html = self.render(anime, MediaTypes.ANIME.value)
        props = self.props(html)
        self.assertEqual(props["card"]["watched"], 30)
        self.assertEqual(props["card"]["total"], 51)
        self.assertEqual(props["card"]["percent"], 59)
        self.assertEqual(props["card"]["progressText"], "30/51 episodes")
        self.assertEqual(props["control"]["openUrl"], "")
        self.assertNotIn("hx-get=\"/progress/", html)

    def test_flat_anime_without_a_total_renders_no_card(self):
        item = Item.objects.create(
            media_id="one-piece",
            source=Sources.MAL.value,
            media_type=MediaTypes.ANIME.value,
            title="One Piece",
            provider_episode_count=None,
        )
        anime = Anime.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=783,
        )
        html = self.render(anime, MediaTypes.ANIME.value)
        self.assertNotIn("data-progress-detail-root", html)
        self.assertNotIn("detail-progress-card__title", html)

    def test_manga_card_reports_chapters_and_hides_unknown_total(self):
        item = Item.objects.create(
            media_id="jujutsu",
            source=Sources.MAL.value,
            media_type=MediaTypes.MANGA.value,
            title="Jujutsu Kaisen",
            number_of_pages=272,
        )
        manga = Manga.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=9,
        )
        manga.max_progress = 272
        html = self.render(manga, MediaTypes.MANGA.value, {"max_progress": 272})
        props = self.props(html)
        self.assertEqual(props["card"]["progressText"], "9/272 chapters")
        self.assertEqual(props["card"]["percent"], 3)
        self.assertEqual(props["control"]["openUrl"], "")

        item_two = Item.objects.create(
            media_id="berserk",
            source=Sources.MAL.value,
            media_type=MediaTypes.MANGA.value,
            title="Berserk",
        )
        manga_two = Manga.objects.create(
            item=item_two,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=5,
        )
        html = self.render(manga_two, MediaTypes.MANGA.value)
        self.assertNotIn("data-progress-detail-root", html)
        self.assertNotIn("detail-progress-card__title", html)

    def test_comic_card_reports_issues(self):
        item = Item.objects.create(
            media_id="sandman",
            source=Sources.COMICVINE.value,
            media_type=MediaTypes.COMIC.value,
            title="The Sandman",
        )
        comic = Comic.objects.create(
            item=item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            progress=3,
        )
        comic.max_progress = 6
        html = self.render(comic, MediaTypes.COMIC.value, {"max_progress": 6})
        props = self.props(html)
        self.assertEqual(props["card"]["progressText"], "3/6 issues")
        self.assertEqual(props["card"]["percent"], 50)


class EpisodeQuickToggleTests(TestCase):
    """Marking an episode watched/unwatched is a direct POST, not the full modal."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(username="toggle", password="x")
        self.client.force_login(self.user)
        self.show = Item.objects.create(
            media_id="show-toggle",
            source=Sources.TMDB.value,
            media_type=MediaTypes.TV.value,
            title="Toggle Show",
            provider_episode_count=4,
        )
        self.tv = TV.objects.create(
            item=self.show,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        self.season_item = Item.objects.create(
            media_id="show-toggle",
            source=Sources.TMDB.value,
            media_type=MediaTypes.SEASON.value,
            season_number=1,
            title="Toggle Show",
            provider_episode_count=2,
        )
        self.season = Season.objects.create(
            item=self.season_item,
            related_tv=self.tv,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        self.episode_item = Item.objects.create(
            media_id="show-toggle",
            source=Sources.TMDB.value,
            media_type=MediaTypes.EPISODE.value,
            season_number=1,
            episode_number=1,
            title="Episode 1",
        )

    def test_quick_toggle_button_does_not_open_the_track_modal(self):
        html = render_to_string(
            "app/components/detail_episode_track_button.html",
            {
                "episode": {
                    "media_id": "show-toggle",
                    "media_type": MediaTypes.EPISODE.value,
                    "source": Sources.TMDB.value,
                    "season_number": 1,
                    "episode_number": 1,
                    "item": self.episode_item,
                    "history": [],
                    "collection_entry": None,
                },
                "user": self.user,
                "detail_return_url": "/details/tmdb/tv/show-toggle/season/1",
            },
            request=RequestFactory().get("/"),
        )
        self.assertIn("data-episode-quick-toggle", html)
        self.assertIn('data-episode-quick-action="watch"', html)
        self.assertIn("hx-post=\"/episode_toggle", html)
        self.assertIn(">Unwatched<", html.replace("\n", "").replace(" ", ""))
        self.assertIn("Episode options", html)
        self.assertIn("data-children-action=\"track\"", html)
        # The quick button itself never points at the track modal.
        quick_start = html.index("data-episode-quick-toggle")
        quick_end = html.index("</button>", quick_start)
        self.assertNotIn("track_modal", html[quick_start:quick_end])

    def test_watch_and_unwatch_post_update_progress_event_and_artwork(self):
        watch_url = reverse("episode_toggle") + "?next=/details/tmdb/tv/show-toggle/season/1"
        with patch(
            "app.save_views.resolve_episode_coordinate",
            return_value=SimpleNamespace(),
        ), patch.object(
            Season,
            "get_episode_item",
            return_value=self.episode_item,
        ):
            watched = self.client.post(
                watch_url,
                {
                    "media_id": "show-toggle",
                    "source": Sources.TMDB.value,
                    "season_number": "1",
                    "episode_number": "1",
                    "library_media_type": "",
                    "action": "watch",
                },
                HTTP_HX_REQUEST="true",
            )
        self.assertEqual(watched.status_code, 200)
        self.assertEqual(
            Episode.objects.filter(related_season=self.season, item=self.episode_item).count(),
            1,
        )
        self.assertContains(watched, 'data-episode-quick-action="unwatch"', html=False)
        self.assertContains(watched, "id=\"episode-artwork-badges-", html=False)
        event = json.loads(watched["HX-Trigger-After-Swap"])["detail-progress-updated"]
        self.assertEqual(event["season"], {"watched": 1, "total": 2, "percent": 50})
        self.assertEqual(event["tv"], {"watched": 1, "total": 4, "percent": 25})
        self.assertEqual(json.loads(watched["HX-Trigger"])["showToast"]["type"], "success")

        with patch.object(
            Season,
            "get_episode_item",
            return_value=self.episode_item,
        ):
            unwatched = self.client.post(
                watch_url,
                {
                    "media_id": "show-toggle",
                    "source": Sources.TMDB.value,
                    "season_number": "1",
                    "episode_number": "1",
                    "library_media_type": "",
                    "action": "unwatch",
                },
                HTTP_HX_REQUEST="true",
            )
        self.assertEqual(unwatched.status_code, 200)
        self.assertFalse(
            Episode.objects.filter(related_season=self.season, item=self.episode_item).exists(),
        )
        self.assertContains(unwatched, 'data-episode-quick-action="watch"', html=False)
        event = json.loads(unwatched["HX-Trigger-After-Swap"])["detail-progress-updated"]
        self.assertEqual(event["season"], {"watched": 0, "total": 2, "percent": 0})
        self.assertEqual(event["tv"], {"watched": 0, "total": 4, "percent": 0})


class ArtworkOverlayTests(TestCase):
    """Ratings and notes are drawn on the artwork across media types."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="overlay",
            password="x",
        )
        self.movie_item = Item.objects.create(
            media_id="overlay-movie",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Overlay Movie",
        )
        self.movie = Movie.objects.create(
            item=self.movie_item,
            user=self.user,
            status=Status.COMPLETED.value,
            score=8.5,
            notes="Watch again",
        )
        self.game_item = Item.objects.create(
            media_id="overlay-game",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Overlay Game",
        )
        self.game = Game.objects.create(
            item=self.game_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
            score=9,
            notes="Great soundtrack",
        )

    def test_media_card_model_exposes_rating_and_notes_overlays(self):
        for item, media, media_type in (
            (self.movie_item, self.movie, MediaTypes.MOVIE.value),
            (self.game_item, self.game, MediaTypes.GAME.value),
        ):
            with self.subTest(media_type=media_type):
                ctx = card_context(
                    {"user": self.user},
                    "library",
                    {"item": item, "media": media},
                )
                overlays = card_model(ctx)["artworkOverlays"]
                self.assertEqual(overlays["rating"]["label"], "8.5" if media_type == "movie" else "9")
                self.assertEqual(overlays["notes"]["title"], "Has notes")
                self.assertTrue(overlays["rating"]["title"].startswith("Your rating:"))

        self.movie.score = None
        self.movie.notes = ""
        self.movie.save(update_fields=["score", "notes"])
        ctx = card_context({"user": self.user}, "library", {"item": self.movie_item, "media": self.movie})
        self.assertEqual(card_model(ctx)["artworkOverlays"], {})

    def test_episode_artwork_badges_show_rating_and_notes(self):
        play = SimpleNamespace(score=8.5, notes="Loved this one", status=Status.COMPLETED.value, dropped=False)
        episode = {
            "media_id": "overlay-episode",
            "media_type": MediaTypes.EPISODE.value,
            "source": Sources.TMDB.value,
            "season_number": 1,
            "episode_number": 2,
            "item": SimpleNamespace(id=5),
            "history": [play],
            "all_history": [play],
            "unwatched_score": None,
        }
        html = render_to_string(
            "app/components/episode_artwork_badges.html",
            {
                "episode": episode,
                "user": self.user,
                "artwork_badges_id": "episode-artwork-badges-5",
                "artwork_badges_position": "top-2 left-2",
            },
        )
        self.assertIn("episode-artwork-badges-5", html)
        self.assertIn("Your rating: 8.5", html)
        self.assertIn(">8.5<", html)
        self.assertIn("Has notes", html)

        episode["history"] = []
        episode["all_history"] = []
        cleared = render_to_string(
            "app/components/episode_artwork_badges.html",
            {
                "episode": episode,
                "user": self.user,
                "artwork_badges_id": "episode-artwork-badges-5",
                "artwork_badges_oob": True,
                "artwork_badges_position": "top-2 left-2",
            },
        )
        self.assertIn('hx-swap-oob="true"', cleared)
        self.assertNotIn("Your rating:", cleared)
        self.assertNotIn("Has notes", cleared)

    def test_detail_poster_badges_use_tracker_score_and_notes(self):
        html = render_to_string(
            "app/components/artwork_badges.html",
            {
                "artwork_rating": "8.5",
                "artwork_has_notes": True,
                "artwork_badges_position": "bottom-3 left-3",
            },
        )
        self.assertIn("Your rating: 8.5", html)
        self.assertIn("Has notes", html)
        self.assertIn("bottom-3 left-3", html)
