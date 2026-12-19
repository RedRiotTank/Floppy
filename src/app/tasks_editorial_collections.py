"""Periodic refresh for ongoing editorial collections."""

from __future__ import annotations

from celery import shared_task


@shared_task(name="Refresh editorial collections")
def refresh_editorial_collections_task():
    """Refresh enabled Whakoom collections and pick up new issues."""
    from app.services import editorial_collections

    return editorial_collections.refresh_due_collections()
