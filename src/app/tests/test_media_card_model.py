"""The card model reads the same answers the media card template renders."""

from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from app.card_surfaces import card_context
from app.media_card_model import (
    _corner_chips,
    _progress_bar,
    _progress_text,
    card_model,
    card_shape,
)
from app.models import Item, MediaTypes, Movie, Sources, Status


class MediaCardModelTest(TestCase):
    """One tracked movie and a podcast, through the library surface."""

    def setUp(self):
        """Create a user and a completed movie."""
        self.user = get_user_model().objects.create_user("model-user", password="x")
        self.item = Item.objects.create(
            media_id="model-1",
            source=Sources.TMDB.value,
            media_type=MediaTypes.MOVIE.value,
            title="Model Movie",
        )
        self.movie = Movie.objects.create(
            item=self.item, user=self.user, status=Status.COMPLETED.value, progress=2,
        )

    def test_shapes(self):
        """Podcasts and music are square, library video is landscape."""
        self.assertEqual(card_shape("movie"), "poster")
        self.assertEqual(card_shape("podcast"), "square")
        self.assertEqual(card_shape("video", video_landscape=True), "landscape")

    def test_movie_model(self):
        """A completed movie has a status chip, its title and a play count."""
        ctx = card_context({"user": self.user}, "library", {"item": self.item, "media": self.movie})
        model = card_model(ctx)
        self.assertEqual(model["title"], "Model Movie")
        self.assertEqual(model["shape"], "poster")
        self.assertEqual(model["statusChip"]["kind"], "status")
        self.assertEqual(model["statusChip"]["status"], Status.COMPLETED.value)
        self.assertIn("model-1", model["href"])


    def test_series_physical_chip_is_top_right_and_coloured_by_progress(self):
        """Comic and manga cards derive their physical chip from volume ownership."""
        for media_type in (MediaTypes.COMIC.value, MediaTypes.MANGA.value):
            with self.subTest(media_type=media_type):
                partial = SimpleNamespace(
                    physical_owned_count=1, physical_total_count=2,
                )
                chip = next(
                    chip
                    for chip in _corner_chips(
                        {"item": self.item, "media": partial, "user": self.user},
                        media_type,
                    )
                    if chip["kind"] == "physical"
                )
                self.assertEqual(chip["position"], "top-right")
                self.assertEqual(chip["color"], "#fbbf24")
                self.assertEqual(chip["text"], "On shelf")

                complete = SimpleNamespace(
                    physical_owned_count=2, physical_total_count=2,
                )
                chip = next(
                    chip
                    for chip in _corner_chips(
                        {"item": self.item, "media": complete, "user": self.user},
                        media_type,
                    )
                    if chip["kind"] == "physical"
                )
                self.assertEqual(chip["color"], "#6ee7b7")
                self.assertEqual(chip["text"], "On shelf")

                none = SimpleNamespace(
                    physical_owned_count=0, physical_total_count=2,
                )
                self.assertEqual(
                    [
                        chip
                        for chip in _corner_chips(
                            {"item": self.item, "media": none, "user": self.user},
                            media_type,
                        )
                        if chip["kind"] == "physical"
                    ],
                    [],
                )

    def test_no_reading_label_chips_on_comic_and_manga_cards(self):
        """Reading labels were removed; the status icon already shows progress."""
        for media_type in (MediaTypes.COMIC.value, MediaTypes.MANGA.value):
            with self.subTest(media_type=media_type):
                media = SimpleNamespace(
                    status=Status.IN_PROGRESS.value,
                    physical_owned_count=1,
                    physical_total_count=2,
                )
                chips = _corner_chips(
                    {"item": self.item, "media": media, "user": self.user},
                    media_type,
                )
                self.assertFalse(
                    [
                        chip
                        for chip in chips
                        if chip.get("kind") == "text"
                        and chip.get("text") in {"Reading", "Fully read", "Plan to read"}
                    ],
                )

    def test_home_cards_show_unified_on_shelf_chip(self):
        """Home comic/manga cards show the same On shelf label as libraries."""
        for media_type in (MediaTypes.COMIC.value, MediaTypes.MANGA.value):
            with self.subTest(media_type=media_type):
                media = SimpleNamespace(
                    status=Status.IN_PROGRESS.value,
                    physical_owned_count=1,
                    physical_total_count=2,
                )
                chips = _corner_chips(
                    {
                        "item": self.item,
                        "media": media,
                        "user": self.user,
                        "home_row_id": "continue",
                    },
                    media_type,
                )
                shelf = next(chip for chip in chips if chip["kind"] == "physical")
                self.assertEqual(shelf["text"], "On shelf")
                self.assertEqual(shelf["position"], "top-right")
                self.assertEqual(shelf["color"], "#fbbf24")

    def test_home_physical_chip_visible_for_all_media_types(self):
        """Every media type uses the same green On shelf chip when owned."""
        for media_type in (
            MediaTypes.GAME.value,
            MediaTypes.BOOK.value,
            MediaTypes.MOVIE.value,
            MediaTypes.TV.value,
            MediaTypes.SEASON.value,
            MediaTypes.ANIME.value,
            MediaTypes.COMIC_ISSUE.value,
        ):
            with self.subTest(media_type=media_type):
                media = SimpleNamespace(physical_owned=True)
                chips = _corner_chips(
                    {
                        "item": self.item,
                        "media": media,
                        "user": self.user,
                        "home_row_id": "shelf",
                    },
                    media_type,
                )
                shelf = next(chip for chip in chips if chip["text"] == "On shelf")
                self.assertEqual(shelf["kind"], "physical")
                self.assertEqual(shelf["position"], "top-right")
                self.assertEqual(shelf["color"], "#6ee7b7")

    def test_game_physical_chip_is_visible_top_right(self):
        """Games keep a visible On shelf mark on Home and library cards."""
        self.user.game_physical_enabled = True
        self.user.save(update_fields=["game_physical_enabled"])
        game_item = Item.objects.create(
            media_id="model-game",
            source=Sources.IGDB.value,
            media_type=MediaTypes.GAME.value,
            title="Model Game",
        )
        game = SimpleNamespace(physical_owned=True)
        for ctx in (
            {"item": game_item, "media": game, "user": self.user},
            {
                "item": game_item,
                "media": game,
                "user": self.user,
                "home_row_id": "games",
            },
        ):
            chips = _corner_chips(ctx, MediaTypes.GAME.value)
            shelf = next(
                chip for chip in chips
                if chip["text"] == "On shelf"
            )
            self.assertEqual(shelf["kind"], "physical")
            self.assertEqual(shelf["position"], "top-right")

    def test_hover_actions(self):
        """The hover buttons track, list and link to history, and hide on public pages."""
        ctx = card_context({"user": self.user}, "library", {"item": self.item, "media": self.movie})
        actions = card_model(ctx)["actions"]
        self.assertEqual(
            [item["title"] for item in actions["items"]],
            ["Add to tracker", "Add to custom lists", "View your activity history"],
        )
        self.assertFalse(actions["clickable"])
        track = actions["items"][0]
        self.assertEqual(track["modal"], "track")
        self.assertTrue(track["target"].startswith("#track-movie-model-1"))
        self.assertEqual(track["vals"]["instance_id"], str(self.movie.id))
        public = card_context({"user": self.user, "public_view": True}, "library", {"item": self.item, "media": self.movie})
        self.assertIsNone(card_model(public)["actions"])
        self.user.clickable_media_cards = True
        self.assertTrue(card_model(ctx)["actions"]["clickable"])

    def test_quick_status_identity_tracks_permissions_and_existing_row(self):
        """Quick actions use the existing tracker and never appear on public cards."""
        ctx = card_context({"user": self.user}, "library", {"item": self.item, "media": self.movie})
        quick = card_model(ctx)["quickStatus"]
        self.assertTrue(quick["tracked"])
        self.assertEqual(quick["status"], Status.COMPLETED.value)
        self.assertEqual(quick["identity"]["instanceId"], self.movie.id)
        self.assertEqual(quick["identity"]["mediaId"], "model-1")
        untracked = card_context({"user": self.user}, "search", {"item": self.item, "media": None})
        self.assertFalse(card_model(untracked)["quickStatus"]["tracked"])
        self.item.source = Sources.MANUAL.value
        self.assertIsNone(card_model(untracked)["quickStatus"])
        self.item.source = Sources.TMDB.value
        public = card_context({"user": self.user, "public_view": True}, "library", {"item": self.item, "media": self.movie})
        self.assertIsNone(card_model(public)["quickStatus"])

    def test_next_episode_chip_has_compact_label(self):
        """The next-episode action exposes a short localized label for phones."""
        media = SimpleNamespace(next_episode_queue=False)
        ctx = {
            "item": self.item,
            "media": media,
            "user": SimpleNamespace(is_authenticated=True, quick_season_update_mobile="next_episode"),
        }
        with patch("app.media_card_model.app_tags.next_episode_url", return_value="/episode/next/"):
            chips = _corner_chips(ctx, "tv")

        self.assertEqual(chips, [{
            "kind": "next-episode",
            "text": "Next ep",
            "compactText": "Next",
            "href": "/episode/next/",
        }])

    def test_next_episode_chip_names_the_episode_for_hover(self):
        """The episode code comes from the link, so hover can say which one is next."""
        media = SimpleNamespace(next_episode_queue=False)
        ctx = {
            "item": self.item,
            "media": media,
            "user": SimpleNamespace(is_authenticated=True, quick_season_update_mobile="next_episode"),
        }
        href = "/details/tmdb/tv/1/show/season/3/episode/5"
        with patch("app.media_card_model.app_tags.next_episode_url", return_value=href):
            chip = _corner_chips(ctx, "tv")[0]

        self.assertEqual(chip["expandedText"], "Next episode: S03E05")
        self.assertEqual(chip["expandedShortText"], "Next ep: S03E05")

    def test_replacement_subtitle_lines_follow_the_saved_display(self):
        """An episode code or release date is as visible at rest as the user's first line."""
        from app.media_card_model import _item_lines

        item = SimpleNamespace(season_number=1, episode_number=14)
        ctx = {"item": item, "user": None, "show_episode_identity": True}
        for use_lines, profile, expected in (
            (True, {"lines": [{"display": "dormant"}], "display": "hover"}, True),
            (True, {"lines": [{"display": "hover"}, {"display": "dormant"}], "display": "hover"}, False),
            (False, {"lines": [], "display": "always"}, True),
            (False, {"lines": [], "display": "hover"}, False),
        ):
            with patch("users.card_metadata.resolve_profile", return_value=profile):
                lines = _item_lines({**ctx, "card_use_lines": use_lines}, "tv")
            self.assertEqual(lines[0]["parts"][0]["text"], "S01 E14")
            self.assertEqual(lines[0]["dormant"], expected, (use_lines, profile))

    def test_discover_actions(self):
        """Discover cards plan or hide a candidate with a POST that targets its row."""
        ctx = card_context(
            {"user": self.user},
            "discover",
            {"item": self.item, "discover_row_key": "trending"},
        )
        plan, hide, lists = card_model(ctx)["actions"]["items"]
        self.assertEqual((plan["kind"], plan["vals"]["action"]), ("post", "planning"))
        self.assertEqual(hide["vals"]["action"], "dismiss")
        self.assertEqual(plan["target"], "#discover-row-trending")
        self.assertEqual(plan["swap"], "outerHTML")
        self.assertEqual(lists["modal"], "lists")

    def test_status_chip_carries_its_color_class(self):
        """The chip's icon keeps the status colour the release card gave it."""
        ctx = card_context({"user": self.user}, "library", {"item": self.item, "media": self.movie})
        chip = card_model(ctx)["statusChip"]
        self.assertEqual(chip["kind"], "status")
        self.assertTrue(chip["colorClass"].startswith("text-"))

    def test_progress_bar_reports_whether_it_stays_visible_at_rest(self):
        """A dormant display keeps the bar on the poster instead of only on hover."""
        media = SimpleNamespace(
            status=Status.IN_PROGRESS.value,
            aggregated_status=None,
            progress=5,
            max_progress=10,
            progress_percentage=50,
        )
        base = {"media": media, "card_show_progress": True}
        shown = _progress_bar({**base, "card_progress_display": "dormant"}, MediaTypes.TV.value)
        hover = _progress_bar({**base, "card_progress_display": "hover"}, MediaTypes.TV.value)
        self.assertEqual(shown, {"percent": 50, "paused": False, "dormant": True})
        self.assertFalse(hover["dormant"])
        self.assertIsNone(_progress_bar({**base, "card_show_progress": False}, MediaTypes.TV.value))


class TvProgressTextTest(TestCase):
    """A show's card counts distinct watched episodes, not furthest positions."""

    def test_continuous_numbering_counts_watched_episodes(self):
        """Seasons numbered 1-62 and 63-117 read as 117 watched, not 62 + 117."""
        media = SimpleNamespace(progress=179, completed_episode_count=117, max_progress=148)
        self.assertEqual(
            _progress_text({"media": media, "user": None}, MediaTypes.TV.value),
            "• 117 / 148 episodes",
        )

    def test_aggregated_progress_is_unchanged(self):
        """Duplicate entries keep their summed value."""
        media = SimpleNamespace(
            progress=5, completed_episode_count=5, aggregated_progress=12, max_progress=20,
        )
        self.assertEqual(
            _progress_text({"media": media, "user": None}, MediaTypes.TV.value),
            "• 12 / 20 episodes",
        )
