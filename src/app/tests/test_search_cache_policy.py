"""Provider search results must not be stored in cache."""

from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase

from app import cache_policy
from app.models import MediaTypes, Sources
from app.providers import services, tmdb


class SearchCachePolicyTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_tmdb_search_does_not_write_cache_inside_search(self):
        payload = {
            "page": 1,
            "total_results": 0,
            "total_pages": 0,
            "results": [],
        }
        with patch("app.providers.tmdb.services.api_request", return_value=payload):
            with cache_policy.bypass_search_cache():
                tmdb.search("movie", "no-cache-query", 1)
        self.assertIsNone(cache.get("search_tmdb_movie_no-cache-query_1"))

    def test_services_search_bypasses_provider_search_cache(self):
        captured = {}

        def fake_search(media_type, query, page, language=None):
            captured["enabled"] = cache_policy.search_cache_enabled()
            return {"page": page, "total_results": 0, "results": []}

        with (
            patch("app.providers.services.tmdb.search", side_effect=fake_search),
            patch("app.providers.services.search_by_id", return_value=None),
        ):
            services.search(
                MediaTypes.MOVIE.value,
                "query",
                1,
                source=Sources.TMDB.value,
            )
        self.assertFalse(captured["enabled"])
        self.assertTrue(cache_policy.search_cache_enabled())

    def test_task_warm_library_images_respects_toggle(self):
        from app import image_cache
        from app.tasks_library_images import warm_library_images_task

        image_cache.set_enabled(False)
        self.assertEqual(warm_library_images_task(), {"disabled": True})
