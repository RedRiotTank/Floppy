"""Resolve detail progress once per template render, including OOB cards."""

from django import template
from django.urls import reverse
from django.utils.translation import gettext as _

from app.models import Anime, Comic, Manga, MediaTypes, Season, TV
from app.services.progress_breakdown import build_progress_breakdown

register = template.Library()


def _positive_int(value):
    """Return ``value`` as a positive int, or None when not a usable total."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _unit_label(media_type):
    if media_type == MediaTypes.MANGA.value:
        return _("chapters")
    if media_type == MediaTypes.COMIC.value:
        return _("issues")
    return _("episodes")


def _format_progress_text(media_type, watched, total):
    try:
        watched = max(0, int(watched or 0))
        total = int(total)
    except (TypeError, ValueError):
        return ""
    return f"{watched}/{total} {_unit_label(media_type)}"


def _simple_progress(context, instance, media_type):
    """Return progress data for flat anime and reading trackers, when total is known."""
    total = None
    watched = getattr(instance, "progress", 0) or 0
    media = context.get("media") if hasattr(context, "get") else None
    metadata = media if isinstance(media, dict) else {}
    details = metadata.get("details") if isinstance(metadata.get("details"), dict) else {}

    if isinstance(instance, Manga):
        total = _positive_int(getattr(instance, "max_progress", None))
        if total is None:
            total = _positive_int(metadata.get("max_progress"))
        if total is None:
            total = _positive_int(details.get("number_of_chapters"))
        if total is None:
            item = getattr(instance, "item", None)
            total = _positive_int(getattr(item, "number_of_pages", None))
        unit = MediaTypes.MANGA.value
    elif isinstance(instance, Comic):
        total = _positive_int(getattr(instance, "max_progress", None))
        if total is None:
            total = _positive_int(metadata.get("max_progress"))
        if total is None:
            total = _positive_int(details.get("number_of_issues") or details.get("issues"))
        unit = MediaTypes.COMIC.value
    elif isinstance(instance, Anime):
        total = _positive_int(getattr(instance, "max_progress", None))
        if total is None:
            item = getattr(instance, "item", None)
            total = _positive_int(getattr(item, "provider_episode_count", None))
        if total is None:
            total = _positive_int(metadata.get("max_progress"))
        unit = MediaTypes.ANIME.value
    else:
        return None

    if total is None:
        return None
    try:
        watched = max(0, int(watched))
    except (TypeError, ValueError):
        watched = 0
    percent = max(0, min(100, round(watched / total * 100)))
    return {
        "watched": watched,
        "total": total,
        "percent": percent,
        "caught_up": False,
        "rewatch_percent": None,
        "rewatch_offset": 0,
        "rewatch_width": 0,
        "rewatch_label": "",
        "run_key": "",
        "progress_text": _format_progress_text(unit, watched, total),
        "simple": True,
    }


def _fallback_tv_progress(instance):
    """Return watched/total for a show or season when the provider breakdown failed."""
    if isinstance(instance, Season):
        watched = len(instance.watched_once_numbers)
        total = _positive_int(getattr(instance, "max_progress", None))
        if total is None:
            item = getattr(instance, "item", None)
            total = _positive_int(getattr(item, "provider_episode_count", None))
            if total is None:
                total = _positive_int(getattr(item, "local_season_episode_count", None))
        return watched, total
    watched = int(getattr(instance, "watched_once_count", 0) or 0)
    item = getattr(instance, "item", None)
    total = _positive_int(getattr(item, "provider_episode_count", None))
    if total is None:
        total = _positive_int(getattr(instance, "max_progress", None))
    return watched, total


def _progress_payload(media_type, watched, total, *, caught_up=False, rewatch_percent=None,
                      rewatch_offset=0, rewatch_width=0, rewatch_label="", run_key=""):
    if watched is None or total is None:
        return None
    percent = max(0, min(100, round(watched / total * 100)))
    return {
        "watched": int(watched),
        "total": int(total),
        "percent": percent,
        "caught_up": bool(caught_up),
        "rewatch_percent": rewatch_percent,
        "rewatch_offset": rewatch_offset or 0,
        "rewatch_width": rewatch_width or 0,
        "rewatch_label": rewatch_label or "",
        "run_key": run_key or "",
        "progress_text": _format_progress_text(media_type, watched, total),
        "simple": False,
    }


@register.simple_tag(takes_context=True)
def detail_progress(context, instance, media_type=None):
    """Share the progress projection with the card."""
    cache = context.render_context.setdefault("detail_progress", {})
    key = (type(instance), instance.pk, media_type)
    if key in cache:
        return cache[key]

    if isinstance(instance, (TV, Season)):
        resolved_type = MediaTypes.SEASON.value if isinstance(instance, Season) else (
            media_type or MediaTypes.TV.value
        )
        breakdown = build_progress_breakdown(
            **({"season": instance} if isinstance(instance, Season) else {"tv": instance}),
        )
        watched = getattr(breakdown, "watched", None)
        total = _positive_int(getattr(breakdown, "total", None))
        percent = getattr(breakdown, "percent", None)
        if percent is None or total is None:
            fallback_watched, fallback_total = _fallback_tv_progress(instance)
            if breakdown.catalogue_unavailable and instance.is_rewatching:
                # A provider outage cannot erase an explicit, locally known pass.
                pass_percent = instance.rewatch_percentage
                rewatch_kwargs = {
                    "rewatch_percent": pass_percent,
                    "rewatch_offset": 0,
                    "rewatch_width": pass_percent or 0,
                    "rewatch_label": _("Rewatching · %(percent)s%%") % {"percent": pass_percent},
                }
            else:
                rewatch_kwargs = {
                    "rewatch_percent": getattr(breakdown, "rewatch_percent", None),
                    "rewatch_offset": getattr(breakdown, "rewatch_offset", 0),
                    "rewatch_width": getattr(breakdown, "rewatch_width", 0),
                    "rewatch_label": getattr(breakdown, "rewatch_label", ""),
                    "run_key": getattr(breakdown, "run_key", ""),
                }
            if fallback_total is not None:
                cache[key] = _progress_payload(
                    resolved_type,
                    fallback_watched,
                    fallback_total,
                    caught_up=False,
                    **rewatch_kwargs,
                )
                return cache[key]
            cache[key] = None
            return None
        cache[key] = breakdown
        return breakdown

    cache[key] = _simple_progress(
        context,
        instance,
        media_type or getattr(getattr(instance, "item", None), "media_type", ""),
    )
    return cache[key]


def _value(display, name):
    """Read a projection value from either the breakdown or its dict payload."""
    if isinstance(display, dict):
        return display.get(name)
    return getattr(display, name, None)


@register.simple_tag(takes_context=True)
def detail_progress_card(context, instance, media_type):
    """Build the shared card and dialog contract for the browser adapter."""
    display = detail_progress(context, instance, media_type)
    watched = _value(display, "watched") if display is not None else None
    total = _value(display, "total") if display is not None else None
    percent = _value(display, "percent") if display is not None else None
    if total is not None and watched is not None and percent is None:
        percent = max(0, min(100, round(watched / total * 100)))
    if total is not None:
        total = int(total)
    if watched is not None:
        watched = int(watched)
    if percent is None or not total:
        percent = None

    rewatch_percent = _value(display, "rewatch_percent") if display is not None else None
    rewatch = None
    if rewatch_percent is not None:
        rewatch = {
            "percent": rewatch_percent,
            "offset": _value(display, "rewatch_offset") or 0,
            "width": _value(display, "rewatch_width") or 0,
            "label": _value(display, "rewatch_label") or "",
        }
    has_breakdown = isinstance(instance, (TV, Season))
    open_url = ""
    if has_breakdown:
        url_name = "season_progress_breakdown" if isinstance(instance, Season) else "tv_progress_breakdown"
        open_url = reverse(url_name, args=[instance.id])
    progress_text = ""
    if watched is not None and total:
        progress_text = _format_progress_text(media_type, watched, total)
    if not progress_text and display is not None:
        progress_text = _value(display, "progress_text") or ""
    return {
        "card": {
            "percent": percent,
            "watched": watched,
            "total": total,
            "progressText": progress_text,
            "hasBreakdown": has_breakdown,
            "caughtUp": bool(_value(display, "caught_up")) if display is not None else False,
            "runKey": (_value(display, "run_key") or "") if display is not None else "",
            "rewatch": rewatch,
        },
        "control": {
            "openUrl": open_url,
            "cancelUrl": reverse("cancel_progress_rewatch"),
            "mediaType": media_type,
            "instanceId": instance.id,
            "tvId": instance.related_tv_id if isinstance(instance, Season) else instance.id,
            "title": instance.item.title,
        },
        "labels": {
            "yourProgress": _("Your Progress"),
            "caughtUp": _("Caught Up"),
            "aboutProgress": _("About your progress"),
            "progressTip": _("Your progress is how much of the show you have watched at least once. While you rewatch, a glowing line shows how far along the rewatch is."),
            "openBreakdown": _("Open the season and episode breakdown"),
            "cancelRewatch": _("Cancel rewatch"),
            "cancelling": _("Cancelling…"),
            "close": _("Close"),
            "loading": _("Loading…"),
            "loadError": _("Your progress could not be loaded. Close this and try again."),
        },
    }
