"""Media-details carousel (trailer + photos) resolution.

Distinct from ``backdrops.py``: that module returns a single horizontal image
(or ``None``) for card art, eagerly consulted on hot paths. This module
returns a multi-item {"video", "photos"} payload for the details page's
carousel, fetched lazily on a cold visit and rendered immediately from
cache on repeat visits. Only media types/sources with a trailer or photo
gallery are supported.
"""

import logging

from django.conf import settings
from django.core.cache import cache

from app.image_cache import rewrite_image_url
from app.models import GameArtwork, MediaTypes, Sources
from app.providers import credentials, services, tmdb

logger = logging.getLogger(__name__)

_TMDB_CAROUSEL_TYPES = (
    MediaTypes.MOVIE.value,
    MediaTypes.TV.value,
    MediaTypes.SEASON.value,
    MediaTypes.ANIME.value,
)
_MAL_CAROUSEL_TYPES = (MediaTypes.ANIME.value, MediaTypes.MANGA.value)
_PUBLIC_CAROUSEL_TTL_SUCCESS = 60 * 60 * 24 * 7
_PUBLIC_CAROUSEL_TTL_ABSENT = 60 * 60 * 24


def _public_carousel_cache_key(source, media_type, media_id):
    return f"public_carousel_v2_{source}_{media_type}_{media_id}"


def _peek_public_carousel(source, media_type, media_id):
    cached = cache.get(_public_carousel_cache_key(source, media_type, media_id))
    if isinstance(cached, dict) and "carousel" in cached:
        return cached["carousel"]
    return None


def carousel_supported(media_type, source):
    """Return whether the given media_type/source combination can have a carousel."""
    if source == Sources.TMDB.value and media_type in _TMDB_CAROUSEL_TYPES:
        return True
    if source == Sources.MAL.value and media_type in _MAL_CAROUSEL_TYPES:
        return True
    if source == Sources.COMICVINE.value and media_type == MediaTypes.COMIC.value:
        return True
    return bool(source == Sources.IGDB.value and media_type == MediaTypes.GAME.value)


def confirmed_empty(media_type, source, media_id, *, season_number=None) -> bool:
    """Return True if a prior fetch already confirmed there's no trailer/photos.

    Cache peek only (never fetches), so a page whose carousel was already
    found empty on an earlier view can render the plain, non-carousel layout
    up front instead of paying for the lazy carousel round trip again.
    """
    if (
        source == Sources.MAL.value and media_type in _MAL_CAROUSEL_TYPES
    ) or (
        source == Sources.COMICVINE.value and media_type == MediaTypes.COMIC.value
    ):
        cached = cache.get(_public_carousel_cache_key(source, media_type, media_id))
        if isinstance(cached, dict) and "carousel" in cached:
            return cached["carousel"] is None
        return False
    if source == Sources.TMDB.value and media_type in _TMDB_CAROUSEL_TYPES:
        data = tmdb.peek_carousel_media(media_type, media_id, season_number=season_number)
        if data is None:
            return False
        if media_type == MediaTypes.SEASON.value:
            show_data = tmdb.peek_carousel_media(MediaTypes.TV.value, media_id)
            if show_data is None and not data["video"] and not data["photos"]:
                return False
            has_overview = bool(
                show_data
                and (data.get("backdrop_path") or data["photos"] or show_data.get("backdrop_path") or show_data["photos"])
                and show_data.get("logos")
            )
        else:
            has_overview = bool(
                (data.get("backdrop_path") or data["photos"]) and data.get("logos")
            )
    elif source == Sources.IGDB.value and media_type == MediaTypes.GAME.value:
        from app.game_artwork import is_stale

        data = cache.get(f"igdb_carousel_v4_{media_id}")
        row = GameArtwork.objects.filter(
            source=Sources.IGDB.value, media_id=str(media_id)
        ).first()
        # No row, or one old enough to be looked up again, means the artwork
        # was never settled (a provider error stores nothing), so the carousel
        # must still load and retry rather than render as empty.
        if row is None or is_stale(row):
            return False
        from app.game_artwork import gallery

        photos = gallery(media_id, cached_only=True)
        if photos is None or photos:
            return False
        has_overview = bool(row.logo_url and row.backdrop_url)
    else:
        return False
    return (
        data is not None
        and not data["video"]
        and not data["photos"]
        and not has_overview
    )


def schedule_game_artwork_warm(media_ids):
    """Queue background carousel lookups so imported games open fully laid out.

    Without it the first visit to each game pays the provider round trips and
    the page reflows when the lazy carousel arrives. Runs on the default
    queue: no page waits on it.
    """
    from app.tasks_backdrops import GAME_ARTWORK_WARM_CHUNK, warm_game_artwork_task

    if not credentials.is_configured(Sources.IGDB.value):
        return 0
    ids = sorted({str(media_id) for media_id in media_ids})
    for start in range(0, len(ids), GAME_ARTWORK_WARM_CHUNK):
        warm_game_artwork_task.delay(ids[start : start + GAME_ARTWORK_WARM_CHUNK])
    return len(ids)


def resolve_carousel_media(
    media_type, source, media_id, *, season_number=None, cached_only=False
) -> dict | None:
    """Resolve gallery artwork; cached_only never calls a provider."""
    if source == Sources.MAL.value and media_type in _MAL_CAROUSEL_TYPES:
        return _resolve_mal_carousel(media_type, media_id, cached_only=cached_only)
    if source == Sources.COMICVINE.value and media_type == MediaTypes.COMIC.value:
        return _resolve_comicvine_carousel(media_id, cached_only=cached_only)
    if source == Sources.TMDB.value and media_type in _TMDB_CAROUSEL_TYPES:
        lookup = tmdb.peek_carousel_media if cached_only else tmdb.carousel_media
        data = lookup(media_type, media_id, season_number=season_number)
        if data is None:
            return None
        photos = [
            {
                "url": rewrite_image_url(tmdb.get_carousel_image_url(photo["file_path"], size="w1280")),
                "thumb_url": rewrite_image_url(tmdb.get_carousel_image_url(photo["file_path"], size="w300")),
            }
            for photo in data["photos"]
        ]
        logo_paths = data.get("logos", [])
        backdrop_path = data.get("backdrop_path") or next(
            (photo["file_path"] for photo in data["photos"] if photo.get("file_path")),
            None,
        )
        backdrop_url = None

        if media_type == MediaTypes.SEASON.value:
            show_data = lookup(MediaTypes.TV.value, media_id)
            if show_data is None:
                return None
            logo_paths = show_data.get("logos", [])
            backdrop_path = backdrop_path or show_data.get("backdrop_path") or next(
                (photo["file_path"] for photo in show_data["photos"] if photo.get("file_path")),
                None,
            )
            if not backdrop_path:
                from app.backdrops import resolve_backdrop

                backdrop_url = resolve_backdrop(
                    {
                        "source": source,
                        "media_type": MediaTypes.TV.value,
                        "media_id": media_id,
                    },
                    allow_network=not cached_only,
                )
        elif not backdrop_path:
            from app.backdrops import resolve_backdrop

            backdrop_url = resolve_backdrop(
                {"source": source, "media_type": media_type, "media_id": media_id},
                allow_network=not cached_only,
            )

        overview = None
        if (backdrop_path or backdrop_url) and logo_paths:
            overview = {
                "url": rewrite_image_url(backdrop_url or tmdb.get_carousel_image_url(backdrop_path, size="w1280")),
                "thumb_url": rewrite_image_url(backdrop_url or tmdb.get_carousel_image_url(backdrop_path, size="w300")),
                "logo_url": rewrite_image_url(tmdb.get_carousel_image_url(logo_paths[0], size="w500")),
            }
            removed_overview = False
            remaining_photos = []
            for photo in photos:
                if not removed_overview and photo["url"] == overview["url"]:
                    removed_overview = True
                    continue
                remaining_photos.append(photo)
            photos = remaining_photos

        hero = None
        if backdrop_path or backdrop_url:
            hero = {
                "url": rewrite_image_url(backdrop_url or tmdb.get_carousel_image_url(backdrop_path, size="w1280")),
                "logo_url": overview["logo_url"] if overview else None,
            }
            if not data["video"] and not photos and not overview:
                # A backdrop with no gallery, trailer or logo still earns a
                # one-image carousel (and the phone hero) instead of nothing.
                photos = [
                    {
                        "url": hero["url"],
                        "thumb_url": rewrite_image_url(backdrop_url or tmdb.get_carousel_image_url(backdrop_path, size="w300")),
                    }
                ]

        if not data["video"] and not photos and not overview:
            return None
        return {"video": data["video"], "photos": photos, "overview": overview, "hero": hero}

    if source == Sources.IGDB.value and media_type == MediaTypes.GAME.value:
        from lists.models import CustomList

        # A visitor is waiting on this fragment: fail fast on a slow or
        # rate-limited provider instead of holding the web worker.
        if cached_only:
            data = cache.get(f"igdb_carousel_v4_{media_id}")
            if data is None:
                if credentials.is_configured(Sources.IGDB.value):
                    return None
                # A missing IGDB key must not hide an already cached provider gallery.
                data = {"video": None, "photos": [], "hero_image_id": None}
        else:
            with services.interactive_request_scope():
                data = CustomList()._get_igdb_carousel_media(media_id)
        photos = [
            {
                # t_screenshot_big_2x and similar named IGDB transforms crop to a
                # fixed canvas; t_1080p only caps resolution, so it keeps the
                # source image's real aspect ratio for the main pane/lightbox.
                "url": rewrite_image_url(_igdb_image_url(image_id)),
                "thumb_url": rewrite_image_url(
                    f"https://images.igdb.com/igdb/image/upload/t_screenshot_med/{image_id}.jpg"
                ),
            }
            for image_id in data["photos"]
        ]
        if cached_only:
            artwork = _game_artwork(media_id, data.get("hero_image_id"), cached_only=True)
            if artwork is None:
                return None
        else:
            with services.interactive_request_scope():
                artwork = _game_artwork(media_id, data.get("hero_image_id"))
        from app.game_artwork import gallery

        with services.interactive_request_scope():
            provider_photos = gallery(media_id, cached_only=cached_only)
        if provider_photos is None:
            return None
        seen = {photo["url"] for photo in photos}
        for photo in provider_photos:
            url = rewrite_image_url(photo["url"])
            if url not in seen:
                photos.append({**photo, "url": url, "thumb_url": rewrite_image_url(photo["thumb_url"])})
                seen.add(url)
        backdrop, logo = artwork["backdrop"], artwork["logo"]
        overview = None
        if backdrop and logo:
            overview = {
                "url": rewrite_image_url(backdrop.url),
                "thumb_url": rewrite_image_url(
                    backdrop.url
                    if backdrop.provider != "igdb"
                    else f"https://images.igdb.com/igdb/image/upload/t_screenshot_big_2x/{backdrop.provider_id}.jpg"
                ),
                "logo_url": rewrite_image_url(logo.url),
            }
            removed_overview = False
            remaining_photos = []
            for photo in photos:
                if not removed_overview and photo["url"] == overview["url"]:
                    removed_overview = True
                    continue
                remaining_photos.append(photo)
            photos = remaining_photos
        if not data["video"] and not photos and not overview:
            return None
        hero = None
        if backdrop:
            hero = {
                "url": rewrite_image_url(backdrop.url),
                "logo_url": overview["logo_url"] if overview else None,
            }
        return {"video": data["video"], "photos": photos, "overview": overview, "hero": hero}

    return None


def _resolve_mal_carousel(media_type, media_id, *, cached_only):
    """Resolve anime/manga carousel art from TMDB (anime) and AniList."""
    cache_key = _public_carousel_cache_key(Sources.MAL.value, media_type, media_id)
    cached = cache.get(cache_key)
    if isinstance(cached, dict) and "carousel" in cached:
        return cached["carousel"]
    if cached_only:
        return None

    result = None
    errored = False
    with services.interactive_request_scope():
        if media_type == MediaTypes.ANIME.value:
            try:
                result = _resolve_anime_tmdb_carousel(media_id)
            except Exception:
                errored = True
                logger.warning(
                    "Anime TMDB carousel lookup failed for %s",
                    media_id,
                    exc_info=True,
                )
        if result is None:
            try:
                result = _resolve_anilist_carousel(media_type, media_id)
            except Exception:
                errored = True
                logger.warning(
                    "AniList carousel lookup failed for %s %s",
                    media_type,
                    media_id,
                    exc_info=True,
                )
    if result is not None:
        cache.set(cache_key, {"carousel": result}, _PUBLIC_CAROUSEL_TTL_SUCCESS)
    elif not errored:
        cache.set(cache_key, {"carousel": None}, _PUBLIC_CAROUSEL_TTL_ABSENT)
    return result


def _resolve_anime_tmdb_carousel(media_id):
    """Resolve a MAL anime to its TMDB TV id and reuse TMDB's carousel."""
    from integrations import anime_mapping

    tmdb_id = None
    tvdb_id = anime_mapping.resolve_provider_series_id(media_id, "tvdb")
    if tvdb_id:
        found = tmdb.find(str(tvdb_id), "tvdb_id") or {}
        tv_results = found.get("tv_results") or []
        if tv_results:
            tmdb_id = tv_results[0].get("id")
    if not tmdb_id:
        tmdb_id = anime_mapping.resolve_provider_series_id(media_id, "tmdb")
    if not tmdb_id:
        return None
    return resolve_carousel_media(
        MediaTypes.TV.value,
        Sources.TMDB.value,
        str(tmdb_id),
        cached_only=False,
    )


def _resolve_anilist_carousel(media_type, media_id):
    """Build a gallery from AniList public artwork and Kitsu wide manga art."""
    from app.providers import anilist

    data = anilist.public_media(media_type, media_id)
    if not data:
        return None

    overview = None
    hero = None
    primary_wide_url = None
    extra_wide_url = None
    banner_url = None
    if data.get("banner"):
        banner_url = rewrite_image_url(data["banner"])

    if media_type == MediaTypes.MANGA.value:
        from app.providers import kitsu

        titles = list(data.get("titles") or [])
        if not titles:
            from app.models import Item

            local_title = (
                Item.objects.filter(
                    media_id=str(media_id),
                    source=Sources.MAL.value,
                    media_type=MediaTypes.MANGA.value,
                )
                .values_list("title", flat=True)
                .first()
            )
            if local_title:
                titles = [local_title]
        try:
            kitsu_wide = kitsu.manga_wide_cover(titles)
        except Exception:
            logger.warning(
                "Kitsu wide manga cover lookup failed for %s",
                media_id,
                exc_info=True,
            )
            kitsu_wide = None
        if kitsu_wide:
            primary_wide_url = rewrite_image_url(kitsu_wide)
        if banner_url:
            if primary_wide_url:
                extra_wide_url = banner_url
            else:
                primary_wide_url = banner_url
    elif banner_url:
        primary_wide_url = banner_url

    if primary_wide_url:
        overview = {"url": primary_wide_url, "thumb_url": primary_wide_url}
        hero = {"url": primary_wide_url, "logo_url": None}

    photos = []
    seen = set()
    if primary_wide_url:
        seen.add(primary_wide_url)
    if extra_wide_url and extra_wide_url not in seen:
        photos.append(
            {
                "url": extra_wide_url,
                "thumb_url": extra_wide_url,
                "width": 1600,
                "height": 900,
            }
        )
        seen.add(extra_wide_url)

    cover_url = data.get("cover")
    if cover_url:
        cover_url = rewrite_image_url(cover_url)
        if cover_url not in seen:
            photos.append(
                {
                    "url": cover_url,
                    "thumb_url": cover_url,
                    "width": 400,
                    "height": 600,
                }
            )
            seen.add(cover_url)

    video = data.get("video")
    if not overview and not photos and not video:
        return None
    return {
        "video": video,
        "photos": photos,
        "overview": overview,
        "hero": hero,
    }


def _resolve_comicvine_carousel(media_id, *, cached_only):
    """Build a comic-volume gallery from its Comic Vine issue covers."""
    cache_key = _public_carousel_cache_key(
        Sources.COMICVINE.value,
        MediaTypes.COMIC.value,
        media_id,
    )
    cached = cache.get(cache_key)
    if isinstance(cached, dict) and "carousel" in cached:
        return cached["carousel"]
    if cached_only:
        return None

    try:
        with services.interactive_request_scope():
            from app.providers import comicvine

            metadata = comicvine.comic(media_id)
    except Exception:
        logger.warning(
            "Comic Vine carousel lookup failed for comic %s",
            media_id,
            exc_info=True,
        )
        return None

    photos = []
    seen = set()
    for issue in metadata.get("issues") or []:
        raw_url = issue.get("image_large") or issue.get("image")
        if not raw_url or raw_url == settings.IMG_NONE:
            continue
        url = rewrite_image_url(raw_url)
        if url in seen:
            continue
        photos.append(
            {
                "url": url,
                "thumb_url": url,
                "width": 400,
                "height": 600,
            }
        )
        seen.add(url)
        if len(photos) >= 24:
            break
    if not photos:
        raw_url = metadata.get("image")
        if raw_url and raw_url != settings.IMG_NONE:
            url = rewrite_image_url(raw_url)
            photos.append(
                {
                    "url": url,
                    "thumb_url": url,
                    "width": 400,
                    "height": 600,
                }
            )

    result = (
        {"video": None, "photos": photos, "overview": None, "hero": None}
        if photos
        else None
    )
    cache.set(
        cache_key,
        {"carousel": result},
        _PUBLIC_CAROUSEL_TTL_SUCCESS if result else _PUBLIC_CAROUSEL_TTL_ABSENT,
    )
    return result


def _igdb_image_url(image_id):
    return f"https://images.igdb.com/igdb/image/upload/t_1080p/{image_id}.jpg"


def _game_artwork(media_id, igdb_hero_image_id, *, cached_only=False):
    """Return the game's logo and backdrop, IGDB artwork being the backdrop fallback."""
    from app.game_artwork import peek, query_for, resolve, stored_query
    from app.game_artwork.base import Art
    from app.providers import igdb

    fallback = (
        Art(_igdb_image_url(igdb_hero_image_id), "igdb", igdb_hero_image_id)
        if igdb_hero_image_id
        else None
    )
    if cached_only:
        artwork = peek(media_id)
        if artwork is not None and (
            artwork["backdrop"] is None or artwork["backdrop"].provider == "igdb"
        ):
            artwork["backdrop"] = fallback or artwork["backdrop"]
        return artwork
    try:
        try:
            query = query_for(media_id, igdb.game(media_id))
        except services.ProviderAPIError:
            query = stored_query(media_id)
            if query is None:
                raise
        return resolve(query, fallback_backdrop=fallback)
    except Exception:
        logger.warning("Game artwork lookup failed for game %s", media_id, exc_info=True)
        return {"logo": None, "backdrop": fallback}
