"""Public Kitsu API lookup for wide manga cover artwork."""

import difflib
import hashlib
import logging
import re
import unicodedata

from django.core.cache import cache

from app.providers import services

logger = logging.getLogger(__name__)

BASE_URL = "https://kitsu.io/api/edge/manga"
CACHE_TIMEOUT = 60 * 60 * 24 * 7
ABSENT_TIMEOUT = 60 * 60 * 6


def _normalize_title(value):
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = text.encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _titles_match(first, second):
    left = _normalize_title(first)
    right = _normalize_title(second)
    if not left or not right:
        return False
    if left == right:
        return True
    if min(len(left), len(right)) >= 5 and (left in right or right in left):
        return True
    return difflib.SequenceMatcher(None, left, right).ratio() >= 0.88


def _cache_key(titles):
    material = "\x1f".join(
        sorted({_normalize_title(title) for title in titles if title})
    )
    return f"kitsu_manga_wide_cover_v1_{hashlib.sha256(material.encode()).hexdigest()[:16]}"


def manga_wide_cover(titles):
    """Return a wide cover/banner URL for a manga from Kitsu, if available."""
    candidates = []
    for title in titles:
        normalized = _normalize_title(title)
        if title and normalized and normalized not in candidates:
            candidates.append(normalized)
    if not candidates:
        return None

    cache_key = _cache_key(candidates)
    cached = cache.get(cache_key)
    if cached is not None:
        return cached or None

    headers = {
        "Accept": "application/vnd.api+json",
        "User-Agent": "Floppy/1.0",
    }
    for query in candidates:
        response = services.api_request(
            "kitsu",
            "GET",
            BASE_URL,
            params={"filter[text]": query, "page[limit]": 5},
            headers=headers,
        )
        for row in (response or {}).get("data") or []:
            attributes = row.get("attributes") or {}
            names = [
                attributes.get("canonicalTitle"),
                *(attributes.get("titles") or {}).values(),
            ]
            if not any(_titles_match(query, name) for name in names if name):
                continue
            cover = attributes.get("coverImage") or {}
            url = cover.get("large") or cover.get("original")
            if url:
                cache.set(cache_key, url, CACHE_TIMEOUT)
                return url

    cache.set(cache_key, "", ABSENT_TIMEOUT)
    return None
