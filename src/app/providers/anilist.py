"""Small public AniList GraphQL client for artwork galleries.

AniList's public API resolves a MyAnimeList ID directly to the matching anime
or manga entry and exposes its banner art, cover art and YouTube trailer. This
is used only for media-detail carousels; it is not a library metadata provider.
"""

import logging

from django.core.cache import cache

from app.models import MediaTypes
from app.providers import services

logger = logging.getLogger(__name__)

BASE_URL = "https://graphql.anilist.co"
MEDIA_CACHE_TIMEOUT = 60 * 60 * 24 * 7
ABSENT_CACHE_TIMEOUT = 60 * 60
MEDIA_QUERY = """
query ($idMal: Int) {
  Media(idMal: $idMal, type: %s) {
    id
    idMal
    bannerImage
    coverImage {
      extraLarge
      large
      medium
    }
    trailer {
      id
      site
    }
    title {
      romaji
      english
      native
    }
  }
}
"""


def _cache_key(media_type, mal_id):
    return f"anilist_public_media_v2_{media_type}_{mal_id}"


def peek_public_media(media_type, mal_id):
    """Return the cached public artwork payload without making a request."""
    payload = cache.get(_cache_key(media_type, mal_id))
    if isinstance(payload, dict):
        return payload.get("media")
    return None


def public_media(media_type, mal_id):
    """Return artwork for a MAL title from AniList's public API."""
    if media_type not in {MediaTypes.ANIME.value, MediaTypes.MANGA.value}:
        return None
    mal_id = str(mal_id or "").strip()
    if not mal_id.isdigit():
        return None

    cache_key = _cache_key(media_type, mal_id)
    cached = cache.get(cache_key)
    if isinstance(cached, dict):
        return cached.get("media")

    anilist_type = (
        "ANIME" if media_type == MediaTypes.ANIME.value else "MANGA"
    )
    response = services.api_request(
        "anilist",
        "POST",
        BASE_URL,
        params={
            "query": MEDIA_QUERY % anilist_type,
            "variables": {"idMal": int(mal_id)},
        },
        headers={"Accept": "application/json"},
    )
    media = (response.get("data") or {}).get("Media") if isinstance(response, dict) else None
    if not isinstance(media, dict):
        cache.set(cache_key, {"media": None}, ABSENT_CACHE_TIMEOUT)
        return None

    trailer = media.get("trailer") or {}
    video = None
    if (
        isinstance(trailer, dict)
        and str(trailer.get("site") or "").lower() == "youtube"
        and trailer.get("id")
    ):
        video = {"key": str(trailer["id"]), "name": "Trailer"}

    cover = media.get("coverImage") or {}
    cover_url = (
        cover.get("extraLarge") or cover.get("large") or cover.get("medium")
        if isinstance(cover, dict)
        else None
    )
    title_data = media.get("title") or {}
    titles = (
        [
            title_data.get(key)
            for key in ("english", "romaji", "native")
            if isinstance(title_data, dict) and title_data.get(key)
        ]
        if isinstance(title_data, dict)
        else []
    )
    data = {
        "banner": media.get("bannerImage") or None,
        "cover": cover_url or None,
        "video": video,
        "titles": titles,
    }
    cache.set(cache_key, {"media": data}, MEDIA_CACHE_TIMEOUT)
    return data
