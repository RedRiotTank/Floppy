"""Social profiles, follows, showcase picks, and per-item privacy.

All visibility decisions live here so the profile page, public share link,
reviews board, and item privacy control agree on what other people may see.
"""

from __future__ import annotations

import secrets
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext

from users.models import (
    Follow,
    ItemPrivacy,
    ProfileShowcaseItem,
    ProfileVisibility,
    User,
)

# Top-level categories shown on a profile. Seasons, episodes and comic issues
# belong to their parent library entry and stay off the profile grids.
PROFILE_MEDIA_TYPES = (
    "movie",
    "tv",
    "anime",
    "manga",
    "comic",
    "book",
    "game",
    "boardgame",
    "music",
    "podcast",
    "video",
)
SHOWCASE_LIMIT = 4


def _profile_models():
    from app.models import (
        TV,
        Anime,
        BoardGame,
        Book,
        Comic,
        Game,
        Manga,
        Movie,
        Music,
        Podcast,
        Video,
    )

    return {
        "movie": Movie,
        "tv": TV,
        "anime": Anime,
        "manga": Manga,
        "comic": Comic,
        "book": Book,
        "game": Game,
        "boardgame": BoardGame,
        "music": Music,
        "podcast": Podcast,
        "video": Video,
    }


def media_type_label(media_type):
    """Return the translated plural label for a profile category."""
    from app.templatetags.app_tags import media_type_readable_plural

    try:
        return str(media_type_readable_plural(media_type))
    except Exception:  # noqa: BLE001 - keep a fallback for unknown categories
        return str(media_type).title()


def entry_href(item):
    """Return the normal detail URL for an item, if it has one."""
    from app.templatetags.app_tags import media_url

    try:
        return media_url(item, prefer_permanent=False)
    except Exception:  # noqa: BLE001
        return ""


def _score_display(user, score):
    if score is None:
        return ""
    try:
        value = user.format_score_for_display(score)
        if value is None:
            return ""
        return str(value)
    except Exception:  # noqa: BLE001
        return str(score)


def _status_label(status):
    if not status:
        return ""
    try:
        from app.models import Status

        return gettext(str(Status(status).label))
    except Exception:  # noqa: BLE001
        return str(status)


def _profile_statuses():
    from app.models import Status

    return [
        Status.COMPLETED.value,
        Status.IN_PROGRESS.value,
        Status.PLANNING.value,
        Status.PAUSED.value,
        Status.DROPPED.value,
    ]


def _review_payload(row, *, for_owner, hidden_watched):
    """Return the review text a profile surface may show for one entry."""
    from app.models.choices import ReviewVisibility
    from app.services import reviews as review_service

    empty = {
        "review_text": "",
        "review_excerpt": "",
        "review_spoiler": False,
        "has_review": False,
    }
    if getattr(row, "rating_only", False):
        return empty
    raw = (getattr(row, "notes", "") or "").strip()
    if not raw:
        return empty
    if for_owner:
        return {
            "review_text": raw,
            "review_excerpt": review_service.excerpt_text(raw, 240),
            "review_spoiler": False,
            "has_review": True,
        }
    if hidden_watched:
        return empty
    if getattr(row, "review_visibility", ReviewVisibility.PRIVATE) != ReviewVisibility.PUBLIC:
        return empty
    if getattr(row, "review_contains_spoilers", False):
        return {
            "review_text": "",
            "review_excerpt": "",
            "review_spoiler": True,
            "has_review": True,
        }
    return {
        "review_text": raw,
        "review_excerpt": review_service.excerpt_text(raw, 240),
        "review_spoiler": False,
        "has_review": True,
    }


def _progress_text(row, media_type, item):
    """Return a compact progress label for an in-progress entry."""
    raw_progress = getattr(row, "progress", 0) or 0
    if (
        not raw_progress
        and not getattr(row, "played_up_to_seconds", None)
        and not getattr(row, "last_seen_status", None)
    ):
        return ""
    progress_value = getattr(row, "formatted_progress", None)
    if progress_value is None:
        progress_value = raw_progress
    progress_value = str(progress_value).strip()
    if not progress_value or progress_value in {"0", "0m", "0 plays"}:
        return ""
    if getattr(row, "progress_is_percentage", False):
        return progress_value
    max_progress = getattr(row, "max_progress", None)
    if max_progress is None and media_type == "book":
        max_progress = getattr(item, "book_max_progress", None)
    if max_progress is None and media_type in {"tv", "anime"}:
        max_progress = getattr(item, "provider_episode_count", None)
    formatted_max = getattr(row, "formatted_max_progress", None)
    if formatted_max and str(formatted_max) != "None":
        max_text = str(formatted_max)
    elif max_progress:
        max_text = str(max_progress)
    else:
        max_text = ""
    if max_text:
        return f"{progress_value} / {max_text}"
    unit = getattr(row, "progress_unit", None)
    if not unit and media_type in {"tv", "anime"}:
        unit = "episodes"
    if unit and unit not in {"minutes", "percentage"}:
        return f"{progress_value} {unit}"
    return progress_value


def _entry_payload(user, media_type, row, privacy, *, for_owner=False):
    from app.models import Status

    item = row.item
    hidden_watched = bool(privacy and privacy.hide_watched)
    hidden_in_library = bool(privacy and privacy.hide_in_library)
    score = getattr(row, "score", None)
    visible_score = None if hidden_watched else score
    status = getattr(row, "status", "") or ""
    visible_status = "" if hidden_watched else status
    title = item.get_display_title(user) or item.title
    review = _review_payload(
        row,
        for_owner=for_owner,
        hidden_watched=hidden_watched,
    )
    updated_at = getattr(row, "updated_at", None)
    completed_at = getattr(row, "end_date", None) or updated_at
    progressed_at = (
        getattr(row, "progressed_at", None)
        or getattr(row, "position_updated_at", None)
        or updated_at
    )
    return {
        "item": item,
        "item_id": item.pk,
        "media_type": media_type,
        "media_type_label": media_type_label(media_type),
        "title": title,
        "image": item.image or "",
        "href": entry_href(item),
        "status": visible_status,
        "status_label": "" if hidden_watched else _status_label(status),
        "score_value": visible_score,
        "score_display": (
            ""
            if hidden_watched
            else _score_display(user, score)
        ),
        "completed": bool(
            not hidden_watched and status == Status.COMPLETED.value,
        ),
        "is_endless": bool(
            not hidden_watched
            and media_type == "game"
            and getattr(row, "is_endless", False)
        ),
        "progress_text": (
            _progress_text(row, media_type, item)
            if visible_status == Status.IN_PROGRESS.value
            else ""
        ),
        **review,
        "hide_in_library": hidden_in_library,
        "hide_watched": hidden_watched,
        "updated_at": updated_at,
        "scored_at": getattr(row, "scored_at", None),
        "completed_at": completed_at,
        "progressed_at": progressed_at,
    }


def build_library_entries(user, *, for_owner=False):
    """Return profile library entries grouped by category in display order.

    For visitors, hidden items are omitted and an item whose watched state is
    hidden carries no status, score or review; the owner still sees their own
    data.
    """
    models = _profile_models()
    privacy = {
        row.item_id: row
        for row in ItemPrivacy.objects.filter(user=user)
    }
    grouped = {media_type: [] for media_type in PROFILE_MEDIA_TYPES}
    for media_type in PROFILE_MEDIA_TYPES:
        model = models.get(media_type)
        if model is None:
            continue
        rows = (
            model.objects.filter(user=user)
            .select_related("item")
            .order_by("-updated_at", "-id")
        )
        seen = set()
        for row in rows:
            if row.item_id in seen:
                continue
            seen.add(row.item_id)
            privacy_row = privacy.get(row.item_id)
            if (
                not for_owner
                and privacy_row is not None
                and privacy_row.hide_in_library
            ):
                continue
            grouped[media_type].append(
                _entry_payload(
                    user,
                    media_type,
                    row,
                    privacy_row if not for_owner else None,
                    for_owner=for_owner,
                ),
            )
    return grouped


def grouped_sections(entries_by_type):
    """Turn a media_type -> entries mapping into ordered template sections."""
    sections = []
    for media_type in PROFILE_MEDIA_TYPES:
        entries = entries_by_type.get(media_type) or []
        if not entries:
            continue
        sections.append(
            {
                "media_type": media_type,
                "label": media_type_label(media_type),
                "entries": entries,
            },
        )
    return sections


def library_sections(entries_by_type):
    """Return library categories with entries split by profile status tab."""
    visible = {
        media_type: [
            entry
            for entry in entries
            if entry.get("status") and not entry.get("hide_watched")
        ]
        for media_type, entries in entries_by_type.items()
    }
    sections = grouped_sections(visible)
    statuses = _profile_statuses()
    for section in sections:
        entries = section["entries"]
        if section["media_type"] == "game":
            endless_entries = [entry for entry in entries if entry.get("is_endless")]
            status_entries = [entry for entry in entries if not entry.get("is_endless")]
        else:
            endless_entries = []
            status_entries = entries
        groups = [
            {
                "value": status,
                "label": _status_label(status),
                "entries": [
                    entry
                    for entry in status_entries
                    if entry.get("status") == status
                ],
            }
            for status in statuses
        ]
        if section["media_type"] == "game":
            groups.append(
                {
                    "value": "online_loop",
                    "label": gettext("Online/Loop games"),
                    "entries": endless_entries,
                },
            )
        section["status_groups"] = groups
    return sections


def _entry_sort_time(entry):
    for key in ("completed_at", "progressed_at", "updated_at"):
        value = entry.get(key)
        if value is not None:
            try:
                return value.timestamp()
            except (AttributeError, OSError, ValueError):
                continue
    return 0.0


def _activity_sort_time(entry):
    """Return the latest completion, rating or review-update timestamp."""
    timestamps = []
    for key in ("completed_at", "scored_at", "updated_at"):
        value = entry.get(key)
        if value is None:
            continue
        try:
            timestamps.append(value.timestamp())
        except (AttributeError, OSError, ValueError):
            continue
    return max(timestamps, default=0.0)


def currently_entries(entries_by_type):
    """Return the visible entries currently in progress, newest activity first."""
    from app.models import Status

    rows = [
        entry
        for entries in entries_by_type.values()
        for entry in entries
        if entry.get("status") == Status.IN_PROGRESS.value
        and not entry.get("hide_watched")
        and not entry.get("hide_in_library")
    ]
    rows.sort(key=_entry_sort_time, reverse=True)
    return rows


def activity_entries(entries_by_type, *, limit=None):
    """Return completed entries with a visible rating or review, newest activity first."""
    rows = [
        entry
        for entries in entries_by_type.values()
        for entry in entries
        if entry.get("completed")
        and not entry.get("hide_watched")
        and not entry.get("hide_in_library")
        and (entry.get("score_display") or entry.get("has_review"))
    ]
    rows.sort(key=_activity_sort_time, reverse=True)
    if limit is not None:
        return rows[:limit]
    return rows


def ratings_sections(entries_by_type):
    """Return rated entries grouped by category, respecting privacy flags."""
    rated = {}
    for media_type, entries in entries_by_type.items():
        rows = [
            entry
            for entry in entries
            if entry.get("score_value") is not None
            and not entry.get("hide_watched")
            and not entry.get("hide_in_library")
        ]
        if rows:
            rows.sort(key=lambda entry: (-(float(entry["score_value"])), entry["title"].casefold()))
            rated[media_type] = rows
    return grouped_sections(rated)


def showcase_groups(user, entries_by_type, *, for_owner=False):
    """Return up to four profile showcase entries per category.

    Explicit picks win. Until the owner picks any, their Favorites tag fills
    the showcase automatically, which also makes existing favorites useful
    without extra setup.
    """
    entry_by_item = {
        entry["item_id"]: entry
        for entries in entries_by_type.values()
        for entry in entries
    }
    rows = list(
        ProfileShowcaseItem.objects.filter(user=user).order_by(
            "media_type",
            "position",
            "id",
        ),
    )
    if rows:
        selected = {}
        for row in rows:
            entry = entry_by_item.get(row.item_id)
            if entry is None:
                continue
            bucket = selected.setdefault(row.media_type, [])
            if len(bucket) < SHOWCASE_LIMIT:
                bucket.append(entry)
        return grouped_sections(selected)

    from app.models import ItemTag, Tag

    favorites = (
        ItemTag.objects.filter(
            tag__user=user,
            tag__kind=Tag.Kind.FAVORITES,
        )
        .select_related("item")
        .order_by("item__title", "item_id")
    )
    selected = {}
    for membership in favorites:
        entry = entry_by_item.get(membership.item_id)
        if entry is None:
            continue
        bucket = selected.setdefault(entry["media_type"], [])
        if len(bucket) < SHOWCASE_LIMIT:
            bucket.append(entry)
    return grouped_sections(selected)


def library_item_ids_by_type(user):
    """Return the item ids the user has saved per profile category."""
    entries = build_library_entries(user, for_owner=True)
    return {
        media_type: {entry["item_id"] for entry in rows}
        for media_type, rows in entries.items()
    }


def selected_showcase_item_ids(user):
    """Return currently saved showcase ids per category."""
    selected = {}
    for row in ProfileShowcaseItem.objects.filter(user=user):
        selected.setdefault(row.media_type, set()).add(row.item_id)
    return selected


def save_showcase(user, selection):
    """Replace the user's showcase picks with validated selections."""
    allowed = library_item_ids_by_type(user)
    cleaned = {}
    for media_type, raw_ids in selection.items():
        if media_type not in PROFILE_MEDIA_TYPES:
            continue
        valid_ids = allowed.get(media_type, set())
        ids = []
        for value in raw_ids:
            try:
                item_id = int(value)
            except (TypeError, ValueError):
                continue
            if item_id in valid_ids and item_id not in ids:
                ids.append(item_id)
            if len(ids) >= SHOWCASE_LIMIT:
                break
        if ids:
            cleaned[media_type] = ids
    with transaction.atomic():
        ProfileShowcaseItem.objects.filter(user=user).delete()
        created = []
        for media_type, ids in cleaned.items():
            for position, item_id in enumerate(ids):
                created.append(
                    ProfileShowcaseItem(
                        user=user,
                        media_type=media_type,
                        item_id=item_id,
                        position=position,
                    ),
                )
        if created:
            ProfileShowcaseItem.objects.bulk_create(created)
    return cleaned


# --- follows -----------------------------------------------------------------


def followers_queryset(user):
    return Follow.objects.filter(following=user, status=Follow.Status.ACCEPTED)


def following_queryset(user):
    return Follow.objects.filter(follower=user, status=Follow.Status.ACCEPTED)


def followers_count(user):
    return followers_queryset(user).count()


def following_count(user):
    return following_queryset(user).count()


def followers_for(user):
    return [
        relation.follower
        for relation in followers_queryset(user).select_related("follower")
    ]


def following_for(user):
    return [
        relation.following
        for relation in following_queryset(user).select_related("following")
    ]


def pending_follow_requests(user):
    return list(
        Follow.objects.filter(
            following=user,
            status=Follow.Status.PENDING,
        )
        .select_related("follower")
        .order_by("-created_at", "-id"),
    )


def follow_relation(viewer, target):
    if (
        not viewer
        or not getattr(viewer, "is_authenticated", False)
        or viewer.pk == target.pk
    ):
        return None
    return Follow.objects.filter(follower=viewer, following=target).first()


def follow_state(viewer, target):
    """Return a compact state dict for the profile follow control."""
    if (
        not viewer
        or not getattr(viewer, "is_authenticated", False)
        or viewer.pk == target.pk
    ):
        return {
            "status": "",
            "is_following": False,
            "is_pending": False,
            "can_follow": False,
        }
    relation = follow_relation(viewer, target)
    status = relation.status if relation is not None else ""
    return {
        "status": status,
        "is_following": status == Follow.Status.ACCEPTED,
        "is_pending": status == Follow.Status.PENDING,
        "can_follow": True,
    }


def profile_access(viewer, profile_user):
    """Return why a viewer may or may not see a profile."""
    is_own = bool(
        viewer
        and getattr(viewer, "is_authenticated", False)
        and viewer.pk == profile_user.pk
    )
    if is_own:
        return "owner"
    if profile_user.profile_visibility == ProfileVisibility.PUBLIC:
        return "public"
    if not viewer or not getattr(viewer, "is_authenticated", False):
        return "login"
    relation = follow_relation(viewer, profile_user)
    if relation is not None and relation.status == Follow.Status.ACCEPTED:
        return "follower"
    if relation is not None and relation.status == Follow.Status.PENDING:
        return "pending"
    return "follow_required"


def is_profile_visible_to(viewer, profile_user):
    """Return whether viewer can see profile content."""
    return profile_access(viewer, profile_user) in {
        "owner",
        "public",
        "follower",
    }


def follow_user(follower, target):
    """Follow or request to follow a user; return the resulting status."""
    if follower.pk == target.pk:
        message = "You cannot follow yourself."
        raise ValueError(message)
    auto_accept = target.profile_visibility == ProfileVisibility.PUBLIC
    with transaction.atomic():
        relation, created = Follow.objects.get_or_create(
            follower=follower,
            following=target,
            defaults={
                "status": (
                    Follow.Status.ACCEPTED
                    if auto_accept
                    else Follow.Status.PENDING
                ),
                "accepted_at": timezone.now() if auto_accept else None,
            },
        )
        if not created:
            if auto_accept and relation.status != Follow.Status.ACCEPTED:
                relation.status = Follow.Status.ACCEPTED
                relation.accepted_at = timezone.now()
                relation.save(update_fields=["status", "accepted_at"])
    return relation.status


def unfollow_user(follower, target):
    """Remove an accepted follow or withdraw a pending request."""
    deleted, _ = Follow.objects.filter(
        follower=follower,
        following=target,
    ).delete()
    return bool(deleted)


def accept_follow_request(owner, request_id):
    """Accept one pending follow request belonging to owner."""
    return bool(
        Follow.objects.filter(
            pk=request_id,
            following=owner,
            status=Follow.Status.PENDING,
        ).update(
            status=Follow.Status.ACCEPTED,
            accepted_at=timezone.now(),
        ),
    )


def reject_follow_request(owner, request_id):
    """Delete one pending follow request belonging to owner."""
    deleted, _ = Follow.objects.filter(
        pk=request_id,
        following=owner,
        status=Follow.Status.PENDING,
    ).delete()
    return bool(deleted)


# --- public profile link -----------------------------------------------------


def ensure_profile_share_token(user):
    """Return a stable unguessable token for the public profile link."""
    if user.profile_share_token:
        return user.profile_share_token
    for _attempt in range(10):
        token = secrets.token_urlsafe(24)
        if User.objects.filter(profile_share_token=token).exists():
            continue
        User.objects.filter(pk=user.pk).update(profile_share_token=token)
        user.profile_share_token = token
        return token
    message = "Could not generate a profile share link."
    raise RuntimeError(message)


def regenerate_profile_share_token(user):
    """Rotate the public profile link, invalidating the old one."""
    for _attempt in range(10):
        token = secrets.token_urlsafe(24)
        if User.objects.filter(profile_share_token=token).exists():
            continue
        User.objects.filter(pk=user.pk).update(profile_share_token=token)
        user.profile_share_token = token
        return token
    message = "Could not regenerate a profile share link."
    raise RuntimeError(message)


def public_profile_path(user):
    """Return the public share path, or empty while the profile is private."""
    if user.profile_visibility != ProfileVisibility.PUBLIC:
        return ""
    token = ensure_profile_share_token(user)
    return reverse("public_profile", kwargs={"token": token})


def user_for_public_token(token):
    """Return the user behind a valid public profile token, or None."""
    token = str(token or "").strip()
    if not token:
        return None
    return User.objects.filter(
        profile_share_token=token,
        profile_visibility=ProfileVisibility.PUBLIC,
        is_active=True,
    ).first()


# --- per-item privacy --------------------------------------------------------


def item_privacy_for(user, item):
    """Return the owner's privacy flags for an item as a plain dict."""
    row = ItemPrivacy.objects.filter(user=user, item=item).first()
    return {
        "hide_in_library": bool(row.hide_in_library) if row else False,
        "hide_watched": bool(row.hide_watched) if row else False,
    }


def set_item_privacy(user, item, *, hide_in_library, hide_watched):
    """Save or clear per-item visibility flags for the owner."""
    hide_in_library = bool(hide_in_library)
    hide_watched = bool(hide_watched)
    if not hide_in_library and not hide_watched:
        ItemPrivacy.objects.filter(user=user, item=item).delete()
    else:
        ItemPrivacy.objects.update_or_create(
            user=user,
            item=item,
            defaults={
                "hide_in_library": hide_in_library,
                "hide_watched": hide_watched,
            },
        )
    return {
        "hide_in_library": hide_in_library,
        "hide_watched": hide_watched,
    }


def hidden_review_item_ids(user):
    """Item ids whose reviews/ratings must stay off public profile surfaces."""
    return set(
        ItemPrivacy.objects.filter(user=user)
        .filter(Q(hide_in_library=True) | Q(hide_watched=True))
        .values_list("item_id", flat=True),
    )


def item_hidden_for_others(owner, item_id):
    """Return whether an item is hidden from other people by its owner."""
    if not owner or not item_id:
        return False
    return ItemPrivacy.objects.filter(user=owner, item_id=item_id).filter(
        Q(hide_in_library=True) | Q(hide_watched=True),
    ).exists()


def can_follow_target(viewer, target):
    """Return whether viewer may send/accept follow actions for target."""
    if not viewer or not getattr(viewer, "is_authenticated", False):
        return False
    if viewer.pk == target.pk:
        return False
    return not bool(getattr(target, "is_test_account", False) or getattr(target, "is_demo", False))
