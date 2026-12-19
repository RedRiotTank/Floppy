"""Prompt and bulk-complete earlier entries when marking one watched or owned.

When a person marks a later episode, manga volume or collected issue while
earlier entries are still missing, the UI asks whether those earlier entries
should be marked too.  The preview endpoint answers that question without
writing anything; the tracking views apply the choice selected in the prompt.
"""

from __future__ import annotations

import logging
import re
from uuid import uuid4

from django.db.models import Q
from django.utils import timezone

from app import cache_utils, physical_ownership
from app.models import (
    ComicIssue,
    ComicIssueOwnership,
    EditorialCollectionIssue,
    Episode,
    Item,
    Manga,
    MangaVolume,
    MediaTypes,
    Sources,
    Status,
)

logger = logging.getLogger(__name__)

CHOICE_ALL = "all"
CHOICE_ONLY = "only"
VALID_CHOICES = frozenset({CHOICE_ALL, CHOICE_ONLY})


def choice_from_request(request):
    """Return the previous-entries choice submitted with a request, if any."""
    value = (request.POST.get("previous_choice") or "").strip().lower()
    return value if value in VALID_CHOICES else ""


def _truthy(value):
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "on", "yes"}


def _number(value):
    match = re.match(r"^\s*(\d+)", str(value or ""))
    return int(match.group(1)) if match else None


def _int(value):
    try:
        return int(str(value or "").strip())
    except (TypeError, ValueError):
        return None


def _episode_watched_numbers(related_season):
    if related_season is None:
        return set()
    try:
        return set(related_season.watched_once_numbers)
    except Exception:  # noqa: BLE001 - defensive fallback for stale caches
        logger.debug("Could not read episode stats", exc_info=True)
    numbers = set()
    rows = Episode.objects.filter(
        related_season=related_season,
        item__episode_number__isnull=False,
        status=Status.COMPLETED.value,
    ).values_list("item__episode_number", flat=True)
    for value in rows:
        number = _int(value)
        if number is not None:
            numbers.add(number)
    return numbers


def _episode_previous_numbers(user, data):
    season_number = _int(data.get("season_number"))
    episode_number = _int(data.get("episode_number"))
    if season_number is None or episode_number is None or episode_number <= 1:
        return []
    media_id = str(data.get("media_id") or "").strip()
    source = str(data.get("source") or "").strip()
    if not media_id or not source:
        return []
    from app.services import metadata_resolution

    library_media_type = (
        str(data.get("library_media_type") or "").strip() or None
    )
    related_season = metadata_resolution.find_tracked_season(
        user,
        media_id,
        source,
        season_number,
        library_media_type=library_media_type,
    )
    watched = _episode_watched_numbers(related_season)
    if episode_number in watched:
        return []
    return [number for number in range(1, episode_number) if number not in watched]


def _manga_for_user(user, media_id, source):
    item = Item.objects.filter(
        media_id=str(media_id or "").strip(),
        source=str(source or Sources.MAL.value).strip(),
        media_type=MediaTypes.MANGA.value,
    ).first()
    if item is None:
        return None, None
    manga = Manga.objects.filter(user=user, item=item).first()
    return manga, item


def _manga_previous_numbers(user, data):
    if not _truthy(data.get("physical_owned")):
        return []
    edition = str(data.get("edition") or "").strip()
    number = _int(data.get("number"))
    if not edition or number is None or number <= 1:
        return []
    manga, _item = _manga_for_user(user, data.get("media_id"), data.get("source"))
    owned = set()
    if manga is not None:
        owned = set(
            MangaVolume.objects.filter(
                manga=manga,
                edition=edition,
                physical_owned=True,
            ).values_list("number", flat=True)
        )
    return [value for value in range(1, number) if value not in owned]


def _comic_previous_targets(user, data):
    if not _truthy(data.get("physical_owned")):
        return []
    collection_issue_id = _int(data.get("collection_issue_id"))
    if collection_issue_id:
        target = (
            EditorialCollectionIssue.objects.select_related("collection")
            .filter(pk=collection_issue_id)
            .first()
        )
        if target is None:
            return []
        rows = list(
            target.collection.issues.all().order_by("sort_order", "pk"),
        )
        target_index = next(
            (index for index, row in enumerate(rows) if row.pk == target.pk),
            None,
        )
        if target_index is None:
            return []
        owned_ids = set(
            ComicIssueOwnership.objects.filter(
                user=user,
                collection_issue__collection_id=target.collection_id,
                physical_owned=True,
            ).values_list("collection_issue_id", flat=True)
        )
        targets = []
        for issue in rows[:target_index]:
            if issue.pk in owned_ids:
                continue
            targets.append(
                {
                    "collection_issue": issue,
                    "collection_issue_id": issue.pk,
                    "issue_media_id": issue.ownership_key,
                    "issue_number": issue.number,
                    "title": issue.title or f"{target.collection.title} #{issue.number}",
                    "image": issue.image or "",
                    "source": issue.source or target.collection.source or "manual",
                },
            )
        return targets

    issue_number = _number(data.get("issue_number"))
    media_id = str(data.get("media_id") or "").strip()
    source = str(data.get("source") or Sources.COMICVINE.value).strip()
    if issue_number is None or issue_number <= 1 or not media_id:
        return []
    comic_item = Item.objects.filter(
        media_id=media_id,
        source=source,
        media_type=MediaTypes.COMIC.value,
    ).first()
    if comic_item is None:
        return []
    owned_media_ids = set(
        ComicIssueOwnership.objects.filter(
            user=user,
            comic_item=comic_item,
            physical_owned=True,
        ).values_list("issue_media_id", flat=True)
    )
    current_media_id = str(data.get("issue_media_id") or "").strip()
    try:
        from app.providers import services

        metadata = services.get_media_metadata(
            MediaTypes.COMIC.value,
            media_id,
            source,
            user=user,
        )
    except Exception:  # noqa: BLE001 - provider unavailable: no prompt
        logger.debug("Could not load comic issues for previous prompt", exc_info=True)
        return []
    issues = metadata.get("issues") or metadata.get("episodes") or []
    targets = []
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        issue_media_id = str(issue.get("media_id") or "").strip()
        if not issue_media_id or issue_media_id == current_media_id:
            continue
        number = _number(issue.get("issue_number"))
        if number is None or number >= issue_number:
            continue
        if issue_media_id in owned_media_ids:
            continue
        targets.append(
            {
                "issue_media_id": issue_media_id,
                "issue_number": str(issue.get("issue_number") or number),
                "title": str(issue.get("title") or f"Issue #{number}")[:500],
                "image": str(issue.get("image") or "")[:500],
                "source": source,
            },
        )
    targets.sort(key=lambda row: _number(row.get("issue_number")) or 0)
    return targets


def _preview_payload(kind, singular, count, target_label):
    if not count:
        return {"needs_prompt": False}
    nouns = {
        "episodes": ("episode", "episodes"),
        "volumes": ("volume", "volumes"),
        "issues": ("issue", "issues"),
    }
    one, many = nouns.get(kind, (singular, singular + "s"))
    if count == 1:
        message = (
            f"You marked {target_label}, but 1 earlier {one} is missing. "
            f"Do you want to mark the earlier {one} too?"
        )
        confirm_label = f"Yes, mark the earlier {one}"
    else:
        message = (
            f"You marked {target_label}, but {count} earlier {many} are missing. "
            f"Do you want to mark all earlier {many} too?"
        )
        confirm_label = f"Yes, mark {count} earlier {many}"
    return {
        "needs_prompt": True,
        "kind": kind,
        "count": count,
        "target_label": target_label,
        "title": "Mark earlier entries",
        "message": message,
        "confirm_label": confirm_label,
        "only_label": "No, only this one",
    }


def preview(user, endpoint, data):
    """Return whether marking the target should prompt for earlier entries."""
    path = str(endpoint or "").split("?", 1)[0].rstrip("/")
    action = path.rsplit("/", 1)[-1]
    is_episode_toggle = action == "episode_toggle"
    is_episode_save = action == "episode_save"
    is_manga_volume = action == "toggle_manga_volume" or path.endswith("/manga/volume")
    is_comic_issue = (
        action == "toggle_comic_issue_ownership"
        or path.endswith("/comics/issue/ownership")
    )
    if not user or not getattr(user, "is_authenticated", False):
        return {"needs_prompt": False}
    if is_episode_toggle:
        if str(data.get("action") or "watch").lower() == "unwatch":
            return {"needs_prompt": False}
        numbers = _episode_previous_numbers(user, data)
        episode_number = _int(data.get("episode_number"))
        return _preview_payload(
            "episodes",
            "episode",
            len(numbers),
            f"Episode {episode_number}",
        )
    if is_episode_save:
        if data.get("instance_id"):
            return {"needs_prompt": False}
        status = str(data.get("status") or Status.COMPLETED.value)
        if status not in {Status.COMPLETED.value, ""}:
            return {"needs_prompt": False}
        numbers = _episode_previous_numbers(user, data)
        episode_number = _int(data.get("episode_number"))
        return _preview_payload(
            "episodes",
            "episode",
            len(numbers),
            f"Episode {episode_number}",
        )
    if is_manga_volume:
        numbers = _manga_previous_numbers(user, data)
        number = _int(data.get("number"))
        return _preview_payload(
            "volumes",
            "volume",
            len(numbers),
            f"Volume {number}",
        )
    if is_comic_issue:
        targets = _comic_previous_targets(user, data)
        number = data.get("issue_number") or ""
        return _preview_payload(
            "issues",
            "issue",
            len(targets),
            f"Issue #{number}",
        )
    return {"needs_prompt": False}


def mark_previous_episodes(related_season, target_number, when=None):
    """Mark every earlier episode of the same season watched; return count."""
    if related_season is None:
        return 0
    watched = _episode_watched_numbers(related_season)
    missing = [
        number
        for number in range(1, target_number or 0)
        if number not in watched
    ]
    if not missing:
        return 0
    watched_at = when or timezone.now()
    marked = 0
    for number in missing:
        try:
            result = related_season.watch(
                number,
                watched_at,
                watch_operation_id=uuid4(),
                status=Status.COMPLETED.value,
            )
        except Exception:  # noqa: BLE001 - one bad episode must not stop others
            logger.warning(
                "Could not mark previous episode %s of %s watched",
                number,
                related_season.pk,
                exc_info=True,
            )
            continue
        if getattr(result, "created", False):
            marked += 1
    if hasattr(related_season, "_episode_stats_cache"):
        delattr(related_season, "_episode_stats_cache")
    try:
        related_season._sync_status_after_episode_change()
    except Exception:  # noqa: BLE001
        logger.debug("Could not sync season status", exc_info=True)
    cache_utils.clear_library_view_caches(
        related_season.user_id,
        media_types=(MediaTypes.EPISODE.value,),
    )
    return marked


def mark_previous_manga_volumes(user, data, manga=None):
    """Mark every earlier volume in the edition owned; return (count, owned, total)."""
    if not _truthy(data.get("physical_owned")):
        return 0, None, None
    edition = str(data.get("edition") or "").strip()
    number = _int(data.get("number"))
    if not edition or number is None or number <= 1:
        return 0, None, None
    if manga is None:
        manga, _item = _manga_for_user(user, data.get("media_id"), data.get("source"))
    if manga is None:
        return 0, None, None
    missing = _manga_previous_numbers(user, data)
    if not missing:
        return 0, None, None

    edition_meta = None
    try:
        from app import manga_volumes

        editions = manga_volumes.get_manga_editions(
            manga.item.title,
            user=user,
        )
        edition_meta = next(
            (entry for entry in editions if str(entry.get("id")) == edition),
            None,
        )
    except Exception:  # noqa: BLE001 - metadata is optional for marking
        logger.debug("Could not load manga edition metadata", exc_info=True)
    volume_map = {}
    if edition_meta:
        for volume in edition_meta.get("volumes") or []:
            volume_map[_int(volume.get("number"))] = volume
    edition_label = (
        str(data.get("edition_label") or "").strip()
        or (edition_meta or {}).get("label")
        or ""
    )[:255]

    marked = 0
    for value in missing:
        existing = MangaVolume.objects.filter(
            manga=manga,
            edition=edition,
            number=value,
        ).first()
        if existing is not None:
            if not existing.physical_owned:
                existing.physical_owned = True
                existing.save(update_fields=["physical_owned"])
                marked += 1
            continue
        meta = volume_map.get(value) or {}
        MangaVolume.objects.create(
            manga=manga,
            edition=edition,
            edition_label=edition_label,
            number=value,
            title=(str(meta.get("title") or "") or f"Volume {value}")[:500],
            image=str(meta.get("image") or "")[:500],
            publisher=str(meta.get("publisher") or "")[:255],
            isbn=str(meta.get("isbn") or "")[:32],
            physical_owned=True,
        )
        marked += 1

    owned_count = MangaVolume.objects.filter(
        manga=manga,
        edition=edition,
        physical_owned=True,
    ).count()
    total_candidates = [
        len(volume_map) if volume_map else 0,
        _int(data.get("edition_total")) or 0,
        int(getattr(manga, "physical_total_count", 0) or 0),
        owned_count,
    ]
    total_count = max(total_candidates)
    physical_ownership.update_series_ownership(manga, owned_count, total_count)
    cache_utils.clear_library_view_caches(
        user.id,
        media_types=(MediaTypes.MANGA.value,),
    )
    return marked, owned_count, total_count


def mark_previous_comic_issues(user, data, comic_item=None):
    """Mark earlier issues/tomos owned; return (count, owned, total)."""
    targets = _comic_previous_targets(user, data)
    if not targets:
        return 0, None, None
    collection_issue_id = _int(data.get("collection_issue_id"))
    collection = None
    if collection_issue_id:
        target = (
            EditorialCollectionIssue.objects.select_related(
                "collection__item",
            )
            .filter(pk=collection_issue_id)
            .first()
        )
        if target is not None:
            collection = target.collection
            if comic_item is None:
                comic_item = collection.item
    if comic_item is None:
        comic_item = Item.objects.filter(
            media_id=str(data.get("media_id") or "").strip(),
            source=str(data.get("source") or Sources.COMICVINE.value).strip(),
            media_type=MediaTypes.COMIC.value,
        ).first()
    if comic_item is None:
        return 0, None, None

    marked = 0
    for row in targets:
        collection_issue = row.get("collection_issue")
        if collection_issue is not None:
            ownership, created = ComicIssueOwnership.objects.update_or_create(
                user=user,
                collection_issue=collection_issue,
                defaults={
                    "comic_item": comic_item,
                    "issue_media_id": row["issue_media_id"],
                    "issue_number": row["issue_number"],
                    "title": row["title"],
                    "image": row["image"],
                    "physical_owned": True,
                },
            )
        else:
            ownership, created = ComicIssueOwnership.objects.update_or_create(
                user=user,
                comic_item=comic_item,
                issue_media_id=row["issue_media_id"],
                defaults={
                    "issue_number": row["issue_number"],
                    "title": row["title"],
                    "image": row["image"],
                    "physical_owned": True,
                },
            )
        if created or not ownership.physical_owned:
            marked += 1
        issue_item = Item.objects.filter(
            media_id=row["issue_media_id"],
            source=row.get("source") or Sources.COMICVINE.value,
            media_type=MediaTypes.COMIC_ISSUE.value,
        ).first()
        if issue_item is not None:
            ComicIssue.objects.filter(user=user, item=issue_item).update(
                physical_owned=True,
            )

    owned_count = ComicIssueOwnership.objects.filter(
        user=user,
        comic_item=comic_item,
        physical_owned=True,
    ).count()
    if collection is not None:
        total_count = collection.issues.count()
    else:
        total_count = max(
            _int(data.get("total_count")) or 0,
            len(targets) + 1,
            owned_count,
        )
    comic_instance = None
    if comic_item is not None:
        from app.models import Comic

        comic_instance = Comic.objects.filter(user=user, item=comic_item).first()
        if comic_instance is not None:
            physical_ownership.update_series_ownership(
                comic_instance,
                owned_count,
                total_count,
            )
    cache_utils.clear_library_view_caches(
        user.id,
        media_types=(MediaTypes.COMIC.value, MediaTypes.COMIC_ISSUE.value),
    )
    return marked, owned_count, total_count
