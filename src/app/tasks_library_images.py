"""Warm artwork for items saved in a library into the persistent image cache."""

from __future__ import annotations

from celery import shared_task


@shared_task(name="Warm library images")
def warm_library_images_task(limit=500):
    """Download missing library artwork so it loads from disk immediately."""
    from app import image_cache

    if not image_cache.is_enabled():
        return {"disabled": True}
    return image_cache.warm_library_images(limit=limit)
