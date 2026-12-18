"""Derived physical ownership state for multi-volume series entries."""

from app.models import MediaTypes


def ownership_state(owned_count, total_count):
    """Return ``complete``, ``partial`` or ``none`` for volume ownership."""
    owned = max(0, int(owned_count or 0))
    total = max(0, int(total_count or 0))
    if total > 0 and owned >= total:
        return "complete"
    if owned > 0:
        return "partial"
    return "none"


def update_series_ownership(instance, owned_count, total_count):
    """Store derived volume counts on a Comic or Manga entry and return state."""
    owned = max(0, int(owned_count or 0))
    total = max(0, int(total_count or 0))
    if total > 0:
        owned = min(owned, total)
    state = ownership_state(owned, total)
    complete = state == "complete"
    if instance is None or not getattr(instance, "pk", None):
        return state
    changed_fields = []
    if instance.physical_owned_count != owned:
        instance.physical_owned_count = owned
        changed_fields.append("physical_owned_count")
    if instance.physical_total_count != total:
        instance.physical_total_count = total
        changed_fields.append("physical_total_count")
    if instance.physical_owned != complete:
        instance.physical_owned = complete
        changed_fields.append("physical_owned")
    if changed_fields:
        instance.save(update_fields=changed_fields)
    return state


def series_ownership_context(media_type, instance, owned_count=0, total_count=0):
    """Return template/card context values for a series ownership summary."""
    if media_type not in {MediaTypes.COMIC.value, MediaTypes.MANGA.value}:
        return {}
    owned = int(owned_count or 0)
    total = int(total_count or 0)
    if instance is not None and not total and not owned:
        owned = int(getattr(instance, "physical_owned_count", 0) or 0)
        total = int(getattr(instance, "physical_total_count", 0) or 0)
    return {
        "physical_owned_count": owned,
        "physical_total_count": total,
        "physical_missing_count": max(total - owned, 0),
        "physical_state": ownership_state(owned, total),
    }
