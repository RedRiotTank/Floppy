"""Shared HTMX fragments for live physical-ownership updates."""

from django.template.loader import render_to_string

from app import physical_ownership


def normalized_ownership_counts(owned_count, total_count):
    """Return clamped owned/total/missing counts and derived state."""
    owned = max(0, int(owned_count or 0))
    total = max(0, int(total_count or 0))
    if total > 0:
        owned = min(owned, total)
    return owned, total, max(total - owned, 0), physical_ownership.ownership_state(
        owned,
        total,
    )


def render_ownership_oob(request, media_type, instance, owned_count, total_count):
    """Render out-of-band chart, summary and title-badge updates for HTMX."""
    owned, total, missing, state = normalized_ownership_counts(
        owned_count,
        total_count,
    )
    if instance is not None and getattr(instance, "pk", None) and total:
        physical_ownership.update_series_ownership(instance, owned, total)
    parts = []
    if total:
        parts.append(
            render_to_string(
                "app/components/ownership_chart.html",
                {
                    "owned_count": owned,
                    "total_count": total,
                    "missing_count": missing,
                    "oob": True,
                },
                request=request,
            ),
        )
    if instance is not None and getattr(instance, "pk", None):
        parts.append(
            render_to_string(
                "app/components/detail_physical_ownership.html",
                {
                    "media_type": media_type,
                    "current_instance": instance,
                    "user": request.user,
                    "physical_owned_count": owned,
                    "physical_total_count": total,
                    "physical_state": state,
                    "physical_ownership_slot_oob": True,
                },
                request=request,
            ),
        )
        parts.append(
            render_to_string(
                "app/components/physical_title_badge.html",
                {
                    "media_type": media_type,
                    "current_instance": instance,
                    "user": request.user,
                    "physical_owned_count": owned,
                    "physical_total_count": total,
                    "physical_state": state,
                    "physical_badge_oob": True,
                },
                request=request,
            ),
        )
    return "".join(parts)
