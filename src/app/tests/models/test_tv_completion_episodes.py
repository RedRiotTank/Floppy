"""Marking a show Completed marks every episode watched, except Specials/OVAs."""

from datetime import UTC, datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from app.models import (
    TV,
    Episode,
    Item,
    MediaTypes,
    Season,
    Sources,
    Status,
)

METADATA_PATH = "app.providers.services.get_media_metadata"


class TVCompletionEpisodesTests(TestCase):
    """Whole-show completion completes regular seasons' episodes only."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="complete-episodes",
            password="x",
        )
        self.tv_item = Item.objects.create(
            media_id="show-1",
            source=Sources.TVDB.value,
            media_type=MediaTypes.TV.value,
            library_media_type=MediaTypes.TV.value,
            title="Show",
        )
        self.tv = TV.objects.create(
            item=self.tv_item,
            user=self.user,
            status=Status.IN_PROGRESS.value,
        )
        self.season_payloads = {
            1: {
                "season_number": 1,
                "season_title": "Season 1",
                "image": "s1.jpg",
                "episodes": [
                    {"episode_number": 1},
                    {"episode_number": 2},
                    {"episode_number": 3},
                    {"episode_number": 4},
                ],
            },
            2: {
                "season_number": 2,
                "season_title": "Season 2",
                "image": "s2.jpg",
                "episodes": [
                    {"episode_number": 1},
                    {"episode_number": 2},
                ],
            },
            3: {
                "season_number": 3,
                "season_title": "OVAs",
                "image": "s3.jpg",
                "episodes": [{"episode_number": 1}],
            },
        }
        self.tv_metadata = {
            "media_id": "show-1",
            "source": Sources.TVDB.value,
            "media_type": MediaTypes.TV.value,
            "title": "Show",
            "max_progress": 10,
            "related": {
                "seasons": [
                    {"season_number": 1},
                    {"season_number": 2},
                    {"season_number": 3},
                ],
            },
        }
        self.tv_metadata.update(
            {
                f"season/{number}": payload
                for number, payload in self.season_payloads.items()
            }
        )

        self.season_items = {}
        self.seasons = {}
        for number in (1, 2):
            item = Item.objects.create(
                media_id="show-1",
                source=Sources.TVDB.value,
                media_type=MediaTypes.SEASON.value,
                library_media_type=MediaTypes.SEASON.value,
                season_number=number,
                title="Show",
                image=f"s{number}.jpg",
            )
            self.season_items[number] = item
        self.season1 = Season.objects.create(
            item=self.season_items[1],
            user=self.user,
            related_tv=self.tv,
            status=Status.IN_PROGRESS.value,
        )
        self.season2 = Season.objects.create(
            item=self.season_items[2],
            user=self.user,
            related_tv=self.tv,
            status=Status.PLANNING.value,
        )
        Season.objects.filter(pk=self.season2.pk).update(
            status=Status.COMPLETED.value,
        )
        self.season2.refresh_from_db()

        self.fixed_date = datetime(2024, 5, 1, 12, tzinfo=UTC)
        self.ep1 = self._add_episode(
            self.season1,
            season_number=1,
            episode_number=1,
            end_date=datetime(2024, 1, 1, 12, tzinfo=UTC),
        )
        self.ep2_dropped = self._add_episode(
            self.season1,
            season_number=1,
            episode_number=2,
            end_date=None,
            status=Status.DROPPED.value,
            dropped=True,
        )
        self.ep4 = self._add_episode(
            self.season1,
            season_number=1,
            episode_number=4,
            end_date=datetime(2024, 1, 4, 12, tzinfo=UTC),
        )

        # Specials (season 0) must remain untouched.
        self.specials_item = Item.objects.create(
            media_id="show-1",
            source=Sources.TVDB.value,
            media_type=MediaTypes.SEASON.value,
            library_media_type=MediaTypes.SEASON.value,
            season_number=0,
            title="Show",
        )
        self.specials = Season.objects.create(
            item=self.specials_item,
            user=self.user,
            related_tv=self.tv,
            status=Status.PLANNING.value,
        )
        self.specials_episode = self._add_episode(
            self.specials,
            season_number=0,
            episode_number=1,
            end_date=None,
            status=Status.DROPPED.value,
            dropped=True,
        )

        # An existing OVA season must stay untouched too.
        self.ova_item = Item.objects.create(
            media_id="show-1",
            source=Sources.TVDB.value,
            media_type=MediaTypes.SEASON.value,
            library_media_type=MediaTypes.SEASON.value,
            season_number=3,
            title="Show",
        )
        self.ova = Season.objects.create(
            item=self.ova_item,
            user=self.user,
            related_tv=self.tv,
            status=Status.PLANNING.value,
        )
        self.ova_episode = self._add_episode(
            self.ova,
            season_number=3,
            episode_number=1,
            end_date=None,
            status=Status.DROPPED.value,
            dropped=True,
        )

    def _add_episode(
        self,
        season,
        *,
        season_number,
        episode_number,
        end_date,
        status=Status.COMPLETED.value,
        dropped=False,
    ):
        item = Item.objects.create(
            media_id="show-1",
            source=Sources.TVDB.value,
            media_type=MediaTypes.EPISODE.value,
            library_media_type=MediaTypes.SEASON.value,
            season_number=season_number,
            episode_number=episode_number,
            title=f"Episode {episode_number}",
        )
        episode = Episode(
            related_season=season,
            item=item,
            end_date=end_date,
            status=status,
            dropped=dropped,
        )
        Episode.objects.bulk_create([episode])
        return Episode.objects.get(pk=episode.pk)

    def _complete_show(self):
        def fake(media_type, _media_id, _source, season_numbers=None, *_a, **_k):
            if media_type == "tv_with_seasons":
                payload = dict(self.tv_metadata)
                for number in season_numbers or []:
                    payload[f"season/{number}"] = self.season_payloads[int(number)]
                return payload
            return dict(self.tv_metadata)

        self.tv.status = Status.COMPLETED.value
        self.tv._pending_end_date = self.fixed_date
        with (
            patch(METADATA_PATH, side_effect=fake),
            patch.object(Item, "fetch_releases"),
        ):
            self.tv.save()

    def test_completed_show_marks_all_regular_season_episodes_watched(self):
        self._complete_show()

        self.season1.refresh_from_db()
        self.season2.refresh_from_db()
        self.assertEqual(self.season1.status, Status.COMPLETED.value)
        self.assertEqual(self.season2.status, Status.COMPLETED.value)

        season1_episodes = Episode.objects.filter(
            related_season=self.season1,
        ).select_related("item")
        self.assertEqual(
            sorted(ep.item.episode_number for ep in season1_episodes),
            [1, 2, 3, 4],
        )
        self.assertTrue(
            all(
                ep.status == Status.COMPLETED.value and not ep.dropped
                for ep in season1_episodes
            ),
        )
        by_number = {ep.item.episode_number: ep for ep in season1_episodes}
        self.assertEqual(
            by_number[1].end_date,
            datetime(2024, 1, 1, 12, tzinfo=UTC),
        )
        self.assertEqual(by_number[2].end_date, self.fixed_date)
        self.assertEqual(by_number[3].end_date, self.fixed_date)

        season2_episodes = list(
            Episode.objects.filter(related_season=self.season2).select_related("item"),
        )
        self.assertEqual(
            sorted(ep.item.episode_number for ep in season2_episodes),
            [1, 2],
        )
        self.assertTrue(
            all(
                ep.status == Status.COMPLETED.value and not ep.dropped
                for ep in season2_episodes
            ),
        )

        self.specials.refresh_from_db()
        self.ova.refresh_from_db()
        self.specials_episode.refresh_from_db()
        self.ova_episode.refresh_from_db()
        self.assertEqual(self.specials.status, Status.PLANNING.value)
        self.assertEqual(self.specials.episodes.count(), 1)
        self.assertEqual(self.specials_episode.status, Status.DROPPED.value)
        self.assertTrue(self.specials_episode.dropped)
        self.assertEqual(self.ova.status, Status.PLANNING.value)
        self.assertEqual(self.ova.episodes.count(), 1)
        self.assertEqual(self.ova_episode.status, Status.DROPPED.value)
        self.assertTrue(self.ova_episode.dropped)

    def test_completed_season_converts_rating_only_row_to_watched_play(self):
        season_item = Item.objects.create(
            media_id="show-1",
            source=Sources.TVDB.value,
            media_type=MediaTypes.SEASON.value,
            library_media_type=MediaTypes.SEASON.value,
            season_number=4,
            title="Show",
        )
        season = Season.objects.create(
            item=season_item,
            user=self.user,
            related_tv=self.tv,
            status=Status.PLANNING.value,
        )
        episode_item = Item.objects.create(
            media_id="show-1",
            source=Sources.TVDB.value,
            media_type=MediaTypes.EPISODE.value,
            library_media_type=MediaTypes.SEASON.value,
            season_number=4,
            episode_number=1,
            title="Rated only",
        )
        Episode.ratings.create(
            related_season=season,
            item=episode_item,
            rating_only=True,
            score=7.5,
            end_date=None,
        )
        season.status = Status.COMPLETED.value
        season._pending_end_date = self.fixed_date
        with patch(
            METADATA_PATH,
            return_value={
                "season_number": 4,
                "season_title": "Season 4",
                "episodes": [{"episode_number": 1}],
            },
        ):
            season.save()

        episode = Episode.objects.get(related_season=season)
        self.assertFalse(episode.rating_only)
        self.assertEqual(episode.status, Status.COMPLETED.value)
        self.assertFalse(episode.dropped)
        self.assertEqual(episode.end_date, self.fixed_date)
        self.assertEqual(float(episode.score), 7.5)

    def test_completed_season_marks_existing_and_missing_episodes_watched(self):
        season_metadata = self.season_payloads[1]
        self.season1.status = Status.COMPLETED.value
        self.season1._pending_end_date = self.fixed_date
        with patch(
            METADATA_PATH,
            return_value=season_metadata,
        ):
            self.season1.save()

        episodes = list(
            Episode.objects.filter(related_season=self.season1).select_related("item"),
        )
        self.assertEqual(
            sorted(ep.item.episode_number for ep in episodes),
            [1, 2, 3, 4],
        )
        self.assertTrue(
            all(
                ep.status == Status.COMPLETED.value and not ep.dropped
                for ep in episodes
            ),
        )
