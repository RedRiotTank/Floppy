from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase

from app.models import MediaTypes
from app.providers import anilist


class AniListPublicMediaTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    @patch("app.providers.services.api_request")
    def test_public_media_normalizes_artwork_and_reuses_cache(self, mock_api):
        mock_api.return_value = {
            "data": {
                "Media": {
                    "id": 1,
                    "idMal": 1,
                    "bannerImage": "https://s4.anilist.co/banner.jpg",
                    "coverImage": {
                        "extraLarge": "https://s4.anilist.co/cover.jpg",
                        "large": "https://s4.anilist.co/cover-large.jpg",
                    },
                    "trailer": {"id": "abc123", "site": "youtube"},
                }
            }
        }

        result = anilist.public_media(MediaTypes.ANIME.value, "1")

        self.assertEqual(result["banner"], "https://s4.anilist.co/banner.jpg")
        self.assertEqual(result["cover"], "https://s4.anilist.co/cover.jpg")
        self.assertEqual(result["video"], {"key": "abc123", "name": "Trailer"})
        self.assertEqual(
            anilist.public_media(MediaTypes.ANIME.value, "1"),
            result,
        )
        mock_api.assert_called_once()

    @patch("app.providers.services.api_request", return_value={"data": {"Media": None}})
    def test_missing_media_is_negative_cached(self, mock_api):
        self.assertIsNone(anilist.public_media(MediaTypes.MANGA.value, "2"))
        self.assertIsNone(anilist.public_media(MediaTypes.MANGA.value, "2"))
        mock_api.assert_called_once()
