"""Cache policy scoped to the active operation.

Search is intentionally never cached: the cache only holds data derived from
items a user actually saved in a library.  Provider search functions read and
write their short-lived result cache through this module, so wrapping a search
in ``bypass_search_cache`` turns every read into a miss and every write into a
no-op without touching provider response parsing.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

from django.core.cache import cache

_search_cache_bypassed = ContextVar("floppy_search_cache_bypassed", default=False)


@contextmanager
def bypass_search_cache():
    """Skip provider search result cache reads and writes in this context."""
    token = _search_cache_bypassed.set(True)
    try:
        yield
    finally:
        _search_cache_bypassed.reset(token)


def search_cache_enabled():
    """Return whether provider search cache reads/writes are allowed."""
    return not _search_cache_bypassed.get()


def get(key, default=None):
    """Read a search cache key unless search caching is bypassed."""
    if not search_cache_enabled():
        return default
    return cache.get(key, default)


def set(key, value, timeout=None, **kwargs):  # noqa: A001 - mirrors django cache.set
    """Write a search cache key unless search caching is bypassed."""
    if not search_cache_enabled():
        return False
    if timeout is None:
        return cache.set(key, value, **kwargs)
    return cache.set(key, value, timeout=timeout, **kwargs)
