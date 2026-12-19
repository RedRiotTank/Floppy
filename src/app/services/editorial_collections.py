"""Editorial collection assignment, import and display helpers."""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Max, Q
from django.urls import reverse
from django.utils import timezone

from app import identifiers
from app.models import (
    Book,
    CollectionEntry,
    Comic,
    ComicIssueOwnership,
    EditorialCollection,
    EditorialCollectionIssue,
    Item,
    MediaTypes,
    Sources,
)

logger = logging.getLogger(__name__)

SUPPORTED_MEDIA_TYPES = {
    MediaTypes.COMIC.value,
    MediaTypes.BOOK.value,
    MediaTypes.COMIC_ISSUE.value,
}


def _clean_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y-%m", "%Y"):
        try:
            return datetime.strptime(text[: len(fmt) + 2], fmt).date()
        except ValueError:
            continue
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _normalize_isbns(value):
    if not value:
        return []
    values = [value] if isinstance(value, str) else list(value)
    normalized = []
    for raw in values:
        text = str(raw or "").strip()
        if text and text not in normalized:
            normalized.append(text)
    return normalized


def _year(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 1000 <= number <= 2999 else None


def _positive_int(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def ensure_collection_item(collection):
    """Return the manual Item facade used by the normal comic/book detail page."""
    if collection.item_id and collection.item is not None:
        item = collection.item
        update_fields = []
        if item.title != collection.title:
            item.title = collection.title
            update_fields.append("title")
        if collection.image and item.image != collection.image:
            item.image = collection.image
            update_fields.append("image")
        if collection.publisher and item.publishers != collection.publisher:
            item.publishers = collection.publisher
            update_fields.append("publishers")
        if collection.description and item.synopsis != collection.description:
            item.synopsis = collection.description
            update_fields.append("synopsis")
        if update_fields:
            item.save(update_fields=update_fields)
        return item

    media_id = f"editorial-collection-{collection.pk}"
    item, created = Item.objects.get_or_create(
        media_id=media_id,
        source=Sources.MANUAL.value,
        media_type=collection.media_type,
        library_media_type=collection.media_type,
        defaults={
            "title": collection.title,
            "image": collection.image or settings.IMG_NONE,
            "publishers": collection.publisher,
            "synopsis": collection.description,
        },
    )
    if not created:
        update_fields = []
        if item.title != collection.title:
            item.title = collection.title
            update_fields.append("title")
        if collection.image and item.image != collection.image:
            item.image = collection.image
            update_fields.append("image")
        if collection.publisher and item.publishers != collection.publisher:
            item.publishers = collection.publisher
            update_fields.append("publishers")
        if collection.description and item.synopsis != collection.description:
            item.synopsis = collection.description
            update_fields.append("synopsis")
        if update_fields:
            item.save(update_fields=update_fields)
    collection.item = item
    collection.save(update_fields=["item"])
    return item


@transaction.atomic
def find_or_create_collection(
    *,
    title,
    publisher="",
    start_year=None,
    end_year=None,
    total_issues=None,
    kind=EditorialCollection.Kind.EDITORIAL_LINE,
    media_type=MediaTypes.COMIC.value,
    language="es",
    country="",
    format="",
    binding="",
    description="",
    image="",
    source="manual",
    source_id="",
    source_url="",
    external_ids=None,
    metadata=None,
    created_by=None,
):
    """Resolve an existing collection or create a new shared catalog parent."""
    clean_title = " ".join(str(title or "").split()).strip()
    if not clean_title:
        raise ValueError("A collection title is required.")
    clean_publisher = identifiers.canonical_publisher(publisher)
    normalized_title = identifiers.normalize_collection_title(clean_title)
    normalized_publisher = identifiers.publisher_key(clean_publisher)
    start_year = _year(start_year)
    end_year = _year(end_year)
    total_issues = _positive_int(total_issues)

    existing = None
    if source_id:
        existing = EditorialCollection.objects.filter(
            source=source,
            source_id=str(source_id),
        ).first()
    if existing is None:
        matches = EditorialCollection.objects.filter(
            normalized_title=normalized_title,
            normalized_publisher=normalized_publisher,
            media_type=media_type,
        )
        if start_year is not None:
            existing = matches.filter(start_year=start_year).first() or matches.filter(
                start_year__isnull=True,
            ).first()
        else:
            existing = matches.order_by("id").first()

    if existing is not None:
        updates = []
        if clean_title and existing.title != clean_title:
            existing.title = clean_title
            updates.append("title")
        if clean_publisher and existing.publisher != clean_publisher:
            existing.publisher = clean_publisher
            updates.append("publisher")
        for field, value in (
            ("start_year", start_year),
            ("end_year", end_year),
            ("total_issues", total_issues),
            ("format", format),
            ("binding", binding),
            ("description", description),
            ("image", image),
            ("source_url", source_url),
            ("language", language),
            ("country", country),
        ):
            if value not in (None, "") and getattr(existing, field) != value:
                setattr(existing, field, value)
                updates.append(field)
        if source and existing.source == "manual" and source != "manual":
            existing.source = source
            updates.append("source")
        if source_id and not existing.source_id:
            existing.source_id = str(source_id)
            updates.append("source_id")
        if external_ids:
            merged = {**(existing.external_ids or {}), **external_ids}
            if merged != (existing.external_ids or {}):
                existing.external_ids = merged
                updates.append("external_ids")
        if metadata:
            merged_meta = {**(existing.metadata or {}), **metadata}
            if merged_meta != (existing.metadata or {}):
                existing.metadata = merged_meta
                updates.append("metadata")
        if updates:
            existing.save()
        ensure_collection_item(existing)
        return existing

    collection = EditorialCollection(
        title=clean_title,
        publisher=clean_publisher,
        normalized_title=normalized_title,
        normalized_publisher=normalized_publisher,
        start_year=start_year,
        end_year=end_year,
        total_issues=total_issues,
        kind=kind,
        media_type=media_type,
        language=language or "es",
        country=country,
        format=format,
        binding=binding,
        description=description,
        image=image,
        source=source or "manual",
        source_id=str(source_id or ""),
        source_url=source_url,
        external_ids=external_ids or {},
        metadata=metadata or {},
        created_by=created_by,
    )
    collection.save()
    ensure_collection_item(collection)
    return collection


def next_collection_number(collection):
    """Return the next available numeric delivery number for *collection*."""
    max_sort = (
        EditorialCollectionIssue.objects.filter(collection=collection)
        .aggregate(value=Max("sort_order"))
        .get("value")
    )
    return identifiers.next_issue_number(max_sort)


@transaction.atomic
def upsert_collection_issue(
    collection,
    number="",
    *,
    title="",
    subtitle="",
    image="",
    published_at=None,
    publisher="",
    isbn=None,
    legal_deposit="",
    barcode="",
    source="",
    source_id="",
    source_url="",
    metadata=None,
    item=None,
    sort_order=None,
):
    """Create or update one numbered delivery slot in a collection."""
    clean_number = identifiers.normalize_issue_number(number)
    if not clean_number:
        clean_number = next_collection_number(collection)
    if sort_order is None:
        sort_order = identifiers.issue_sort_order(clean_number)
    else:
        try:
            sort_order = Decimal(str(sort_order))
        except InvalidOperation:
            sort_order = identifiers.issue_sort_order(clean_number)

    if item is not None:
        EditorialCollectionIssue.objects.filter(item=item).exclude(
            collection=collection,
            number=clean_number,
        ).update(item=None)

    issue, created = EditorialCollectionIssue.objects.get_or_create(
        collection=collection,
        number=clean_number,
        defaults={
            "sort_order": sort_order,
            "title": title or (item.title if item is not None else ""),
            "subtitle": subtitle,
            "image": image or (item.image if item is not None else ""),
            "published_at": _clean_date(published_at),
            "publisher": identifiers.canonical_publisher(
                publisher or (item.publishers if item is not None else "")
            ),
            "isbn": _normalize_isbns(isbn or (item.isbn if item is not None else [])),
            "legal_deposit": identifiers.normalize_legal_deposit(legal_deposit),
            "barcode": barcode or "",
            "source": source or (item.source if item is not None else "manual"),
            "source_id": str(source_id or ""),
            "source_url": source_url or "",
            "metadata": metadata or {},
            "item": item,
        },
    )
    if not created:
        updates = []
        values = {
            "title": title,
            "subtitle": subtitle,
            "image": image,
            "publisher": identifiers.canonical_publisher(publisher) if publisher else "",
            "legal_deposit": identifiers.normalize_legal_deposit(legal_deposit),
            "barcode": barcode,
            "source": source,
            "source_id": str(source_id or "") if source_id else "",
            "source_url": source_url,
        }
        for field, value in values.items():
            if value not in (None, "") and getattr(issue, field) != value:
                setattr(issue, field, value)
                updates.append(field)
        if published_at and issue.published_at != _clean_date(published_at):
            issue.published_at = _clean_date(published_at)
            updates.append("published_at")
        if isbn:
            normalized_isbns = _normalize_isbns(isbn)
            if normalized_isbns != (issue.isbn or []):
                issue.isbn = normalized_isbns
                updates.append("isbn")
        if item is not None and issue.item_id != item.pk:
            issue.item = item
            updates.append("item")
            if not issue.title:
                issue.title = item.title
                updates.append("title")
            if not issue.image and item.image:
                issue.image = item.image
                updates.append("image")
        if metadata:
            merged = {**(issue.metadata or {}), **metadata}
            if merged != (issue.metadata or {}):
                issue.metadata = merged
                updates.append("metadata")
        if sort_order != issue.sort_order:
            issue.sort_order = sort_order
            updates.append("sort_order")
        if updates:
            issue.save(update_fields=list(dict.fromkeys(updates)))
    return issue


@transaction.atomic
def assign_item_to_collection(
    item,
    collection,
    number="",
    *,
    title="",
    image="",
    publisher="",
    published_at=None,
    isbn=None,
    legal_deposit="",
    source="",
    source_id="",
    source_url="",
    metadata=None,
):
    """Attach an existing loose catalog Item to a collection delivery slot."""
    if item.media_type not in SUPPORTED_MEDIA_TYPES:
        raise ValueError("Only comics, books and comic issues can join a collection.")
    if not collection.item_id:
        ensure_collection_item(collection)
    if not number:
        number = next_collection_number(collection)
    issue = upsert_collection_issue(
        collection,
        number,
        title=title or item.title,
        image=image or item.image,
        published_at=published_at or item.release_datetime,
        publisher=publisher or item.publishers,
        isbn=isbn or item.isbn,
        legal_deposit=legal_deposit or item.legal_deposit,
        source=source or "manual",
        source_id=source_id,
        source_url=source_url or item.source_url,
        metadata=metadata,
        item=item,
    )
    if issue.legal_deposit and item.legal_deposit != issue.legal_deposit:
        item.legal_deposit = issue.legal_deposit
        item.save(update_fields=["legal_deposit"])
    return issue


@transaction.atomic
def unassign_item_from_collection(item, collection=None):
    """Detach an item from its collection slot while preserving imported slots."""
    queryset = EditorialCollectionIssue.objects.filter(item=item)
    if collection is not None:
        queryset = queryset.filter(collection=collection)
    removed = 0
    for issue in queryset.select_related("collection"):
        if issue.source == "manual" and not issue.source_id:
            issue.delete()
        else:
            issue.item = None
            issue.save(update_fields=["item"])
        removed += 1
    return removed


def issue_ownership_key(issue):
    """Return the stable ownership key for a collection issue."""
    return issue.ownership_key


def collection_issues(collection):
    """Return ordered member slots with linked items."""
    return list(
        collection.issues.select_related("item")
        .order_by("sort_order", "number", "id"),
    )


def user_owned_issue_ids(user, collection):
    """Return the collection issue ids the user owns physically."""
    if user is None or not getattr(user, "is_authenticated", False):
        return set()
    return set(
        ComicIssueOwnership.objects.filter(
            user=user,
            collection_issue__collection=collection,
            physical_owned=True,
        ).values_list("collection_issue_id", flat=True),
    )


def collection_progress(user, collection):
    """Return owned/missing ids and counts for one collection."""
    issues = collection_issues(collection)
    owned_ids = user_owned_issue_ids(user, collection)
    owned = [issue for issue in issues if issue.pk in owned_ids]
    missing = [issue for issue in issues if issue.pk not in owned_ids]
    return {
        "issues": issues,
        "owned": owned,
        "missing": missing,
        "owned_count": len(owned),
        "total_count": len(issues),
        "missing_count": len(missing),
    }


def collection_media_metadata(collection):
    """Return provider-shaped comic metadata built from stored collection slots."""
    issues = collection_issues(collection)
    issue_rows = []
    for issue in issues:
        row = issue.as_issue_dict()
        if issue.item is not None:
            row["item_id"] = issue.item_id
            if not row["image"]:
                row["image"] = issue.item.image
                row["image_large"] = issue.item.image
        issue_rows.append(row)
    start_date = str(collection.start_year) if collection.start_year else None
    details = {
        "start_date": start_date,
        "publisher": collection.publisher,
        "issues_count": len(issues),
    }
    if collection.format:
        details["format"] = collection.format
    if collection.binding:
        details["binding"] = collection.binding
    if collection.language:
        details["language"] = collection.language
    item = collection.item
    return {
        "media_id": item.media_id if item else f"editorial-collection-{collection.pk}",
        "source": item.source if item else Sources.MANUAL.value,
        "media_type": collection.media_type,
        "title": collection.title,
        "image": collection.image or (item.image if item else settings.IMG_NONE),
        "synopsis": collection.description or "",
        "max_progress": None,
        "last_issue_id": issue_rows[-1]["media_id"] if issue_rows else None,
        "last_issue_number": issue_rows[-1]["issue_number"] if issue_rows else None,
        "details": details,
        "authors_full": [],
        "related": {"recommendations": []},
        "issues": issue_rows,
        "collection_id": collection.pk,
        "collection_source": collection.source,
        "collection_issue_count": len(issue_rows),
    }


def collection_detail_url(collection):
    """Return the detail URL for a collection's manual Item facade."""
    item = collection.item
    if item is None:
        return ""
    try:
        from app.templatetags.app_tags import media_url

        return media_url(item)
    except Exception:  # pragma: no cover - defensive template fallback
        return reverse(
            "media_details",
            kwargs={
                "source": item.source,
                "media_type": item.media_type,
                "media_id": item.media_id,
                "title": item.title,
            },
        )


def collection_summary(collection, user=None):
    """Return lightweight collection data for cards and panels."""
    issue_count = collection.issues.count()
    owned_count = 0
    if user is not None and getattr(user, "is_authenticated", False):
        owned_count = ComicIssueOwnership.objects.filter(
            user=user,
            collection_issue__collection=collection,
            physical_owned=True,
        ).count()
    return {
        "id": collection.pk,
        "title": collection.title,
        "publisher": collection.publisher,
        "start_year": collection.start_year,
        "end_year": collection.end_year,
        "total_issues": collection.total_issues,
        "issue_count": issue_count,
        "owned_count": owned_count,
        "missing_count": max(issue_count - owned_count, 0),
        "media_type": collection.media_type,
        "kind": collection.get_kind_display(),
        "href": collection_detail_url(collection),
        "source": collection.source,
        "can_refresh": bool(
            collection.source == "whakoom"
            and (collection.source_url or collection.source_id)
        ),
        "status": ((collection.metadata or {}).get("whakoom") or {}).get(
            "status",
            "",
        ),
        "last_synced_at": collection.last_synced_at,
        "sync_enabled": collection.sync_enabled,
        "sync_error": collection.sync_error,
    }


def panel_context(user, item):
    """Build the detail sidebar data for assigning an item to a collection."""
    if item is None:
        return None
    current_issue = (
        EditorialCollectionIssue.objects.filter(item=item)
        .select_related("collection")
        .order_by("collection_id", "sort_order")
        .first()
    )
    parent_collection = EditorialCollection.objects.filter(item=item).first()
    collections = list(
        EditorialCollection.objects.order_by("normalized_title", "id").values(
            "id",
            "title",
            "publisher",
            "start_year",
        ),
    )
    return {
        "item_id": item.pk,
        "current_issue": current_issue,
        "parent_collection": parent_collection,
        "parent_href": (
            collection_detail_url(parent_collection) if parent_collection else ""
        ),
        "collections": collections,
    }


def parse_collection_query(query):
    """Return a parsed query object from either text or an existing value."""
    if isinstance(query, identifiers.ParsedSearchQuery):
        return query
    return identifiers.parse_search_query(query)


def search_collections(user, query, media_type=None, limit=24):
    """Return collections matching local text/structured filters."""
    parsed = parse_collection_query(query)
    queryset = EditorialCollection.objects.annotate(
        issue_count=Count("issues", distinct=True),
    )
    if media_type in {MediaTypes.COMIC.value, MediaTypes.BOOK.value}:
        queryset = queryset.filter(media_type=media_type)
    elif media_type is not None:
        return []
    else:
        queryset = queryset.filter(
            media_type__in=(MediaTypes.COMIC.value, MediaTypes.BOOK.value),
        )

    if parsed.free_text:
        text = parsed.free_text
        normalized = identifiers.normalize_collection_title(text)
        issue_filter = Q(issues__title__icontains=text)
        if normalized:
            issue_filter |= Q(issues__number=identifiers.normalize_issue_number(text))
        legal = identifiers.normalize_legal_deposit(text)
        if legal:
            issue_filter |= Q(issues__legal_deposit=legal)
        queryset = queryset.filter(
            Q(title__icontains=text)
            | Q(publisher__icontains=text)
            | Q(normalized_title__icontains=normalized)
            | issue_filter,
        ).distinct()
    if parsed.collection:
        normalized = identifiers.normalize_collection_title(parsed.collection)
        queryset = queryset.filter(
            Q(normalized_title__icontains=normalized)
            | Q(title__icontains=parsed.collection),
        )
    if parsed.publisher:
        key = identifiers.publisher_key(parsed.publisher)
        queryset = queryset.filter(
            Q(normalized_publisher__icontains=key)
            | Q(publisher__icontains=parsed.publisher),
        )
    if parsed.year:
        year = _year(parsed.year)
        if year:
            queryset = queryset.filter(
                Q(start_year=year)
                | Q(end_year=year)
                | Q(start_year__lte=year, end_year__gte=year),
            )
    if parsed.number:
        queryset = queryset.filter(
            issues__number=identifiers.normalize_issue_number(parsed.number),
        ).distinct()
    if parsed.legal_deposit:
        queryset = queryset.filter(
            issues__legal_deposit=identifiers.normalize_legal_deposit(
                parsed.legal_deposit,
            ),
        ).distinct()

    results = []
    for collection in queryset.order_by(
        "normalized_title",
        "id",
    )[: max(limit, 1) * 2]:
        matched_issue = None
        if parsed.free_text or parsed.number or parsed.legal_deposit:
            issues = collection.issues.select_related("item").order_by(
                "sort_order",
                "number",
            )
            if parsed.number:
                issues = issues.filter(
                    number=identifiers.normalize_issue_number(parsed.number),
                )
            if parsed.legal_deposit:
                issues = issues.filter(
                    legal_deposit=identifiers.normalize_legal_deposit(
                        parsed.legal_deposit,
                    ),
                )
            if parsed.free_text:
                text = parsed.free_text
                issues = issues.filter(
                    Q(title__icontains=text)
                    | Q(subtitle__icontains=text)
                    | Q(number=identifiers.normalize_issue_number(text)),
                )
            matched_issue = issues.first()
        results.append(
            {
                "collection": collection,
                "issue": matched_issue,
                "summary": collection_summary(collection, user),
            },
        )
        if len(results) >= limit:
            break
    return results


def search_local_identifier(user, media_type, query, limit=24):
    """Search local collection slots by Depósito Legal or normal query."""
    parsed = parse_collection_query(query)
    issue_qs = EditorialCollectionIssue.objects.select_related(
        "collection",
        "item",
    ).filter(
        collection__media_type__in=(
            MediaTypes.COMIC.value,
            MediaTypes.BOOK.value,
        ),
    )
    if parsed.legal_deposit:
        issue_qs = issue_qs.filter(legal_deposit=parsed.legal_deposit)
    elif parsed.number and parsed.collection:
        issue_qs = issue_qs.filter(
            collection__normalized_title__icontains=identifiers.normalize_collection_title(
                parsed.collection,
            ),
            number=identifiers.normalize_issue_number(parsed.number),
        )
    else:
        return []
    if media_type in {MediaTypes.COMIC.value, MediaTypes.BOOK.value}:
        issue_qs = issue_qs.filter(collection__media_type=media_type)
    return [
        {
            "collection": issue.collection,
            "issue": issue,
            "summary": collection_summary(issue.collection, user),
        }
        for issue in issue_qs[:limit]
    ]


def _item_title_candidates(item):
    return identifiers.normalize_text(item.title)


def match_items_for_collection(collection, *, apply=False):
    """Return/match loose catalog Items that are probably collection members."""
    issues = [
        issue
        for issue in collection.issues.select_related("item").order_by(
            "sort_order",
            "number",
        )
        if issue.item_id is None
    ]
    if not issues:
        return []
    candidate_items = list(
        Item.objects.filter(
            media_type__in=(collection.media_type, MediaTypes.COMIC_ISSUE.value),
        )
        .exclude(editorial_collection__isnull=False)
        .exclude(editorial_collection_issues__isnull=False)
        .order_by("id"),
    )
    used_item_ids = set()
    matches = []
    for issue in issues:
        best_item = None
        best_score = 0
        issue_norm = identifiers.normalize_text(issue.title)
        issue_legal = identifiers.normalize_legal_deposit(issue.legal_deposit)
        issue_isbns = set(_normalize_isbns(issue.isbn))
        for item in candidate_items:
            if item.pk in used_item_ids:
                continue
            score = 0
            item_norm = _item_title_candidates(item)
            if issue_legal and item.legal_deposit == issue_legal:
                score = max(score, 120)
            item_isbns = set(_normalize_isbns(item.isbn))
            if issue_isbns and item_isbns and issue_isbns.intersection(item_isbns):
                score = max(score, 120)
            if item.series_name and identifiers.normalize_collection_title(
                item.series_name,
            ) == collection.normalized_title:
                try:
                    if (
                        item.series_position is not None
                        and identifiers.issue_sort_order(issue.number)
                        == Decimal(str(int(item.series_position)))
                    ):
                        score = max(score, 110)
                except (TypeError, ValueError, InvalidOperation):
                    pass
            if issue_norm and item_norm:
                if issue_norm == item_norm:
                    score = max(score, 100)
                elif len(issue_norm) >= 8 and (
                    issue_norm in item_norm or item_norm in issue_norm
                ):
                    score = max(score, 75)
            if score > best_score:
                best_score = score
                best_item = item
        if best_item is not None and best_score >= 90:
            used_item_ids.add(best_item.pk)
            matches.append((issue, best_item, best_score))
            if apply:
                issue.item = best_item
                if not issue.legal_deposit and best_item.legal_deposit:
                    issue.legal_deposit = best_item.legal_deposit
                if not issue.isbn and best_item.isbn:
                    issue.isbn = _normalize_isbns(best_item.isbn)
                if not issue.image and best_item.image:
                    issue.image = best_item.image
                issue.save(update_fields=["item", "legal_deposit", "isbn", "image"])
                if issue.legal_deposit and not best_item.legal_deposit:
                    best_item.legal_deposit = issue.legal_deposit
                    best_item.save(update_fields=["legal_deposit"])
    return matches


def sync_ownership_from_linked_items(user, collection):
    """Mark slots owned when the linked loose item is already owned by user."""
    if user is None or not getattr(user, "is_authenticated", False):
        return 0
    marked = 0
    for issue in collection.issues.select_related("item"):
        if issue.item_id is None:
            continue
        item = issue.item
        owned = (
            Comic.objects.filter(user=user, item=item, physical_owned=True).exists()
            or Book.objects.filter(user=user, item=item, physical_owned=True).exists()
            or CollectionEntry.objects.filter(user=user, item=item).exists()
        )
        if not owned:
            continue
        _ownership, created = ComicIssueOwnership.objects.update_or_create(
            user=user,
            collection_issue=issue,
            defaults={
                "comic_item": collection.item,
                "issue_media_id": issue.ownership_key,
                "issue_number": issue.number,
                "title": issue.title,
                "image": issue.image,
                "physical_owned": True,
            },
        )
        if created:
            marked += 1
    return marked


_COLLECTION_QUERY_STOPWORDS = {
    "libro",
    "libros",
    "coleccion",
    "colección",
    "edicion",
    "edición",
    "comic",
    "comics",
    "cómics",
    "tomo",
    "tomos",
    "serie",
    "volumen",
    "vol",
    "de",
    "del",
    "la",
    "el",
    "los",
    "las",
    "y",
}
_SPANISH_TITLE_SMALL_WORDS = {
    "de",
    "del",
    "la",
    "las",
    "los",
    "el",
    "y",
    "e",
    "a",
    "en",
    "con",
    "para",
    "por",
    "un",
    "una",
    "al",
}


def _tebeosfera_query_terms(collection_title, publisher="", start_year=None):
    """Return a few Tebeosfera search queries for a collection title."""
    normalized = identifiers.normalize_collection_title(collection_title)
    tokens = list(
        dict.fromkeys(
            token
            for token in normalized.split()
            if token not in _COLLECTION_QUERY_STOPWORDS and len(token) > 1
        ),
    )
    if not tokens:
        tokens = list(
            dict.fromkeys(
                token for token in normalized.split() if len(token) > 1
            ),
        )

    # Preserve hyphenated compounds ("Spider-Man" -> "spiderman") while also
    # dropping split tokens ("spider man"), since Tebeosfera titles often use
    # the compact form and require all query terms to match.
    cleaned_title = re.sub(
        r"\((?:19|20)\d{2}(?:\s*[-–]\s*(?:19|20)\d{2})?\)",
        " ",
        str(collection_title or ""),
    )
    compact_words = []
    for raw_word in re.split(r"[\s/:;,.()\[\]|]+", cleaned_title):
        word = re.sub(r"[^0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ]", "", raw_word).lower()
        if (
            word
            and not word.isdigit()
            and word not in _COLLECTION_QUERY_STOPWORDS
            and len(word) > 1
            and word not in compact_words
        ):
            compact_words.append(word)

    publisher_words = [
        token
        for token in identifiers.normalize_text(
            identifiers.canonical_publisher(publisher),
        ).split()
        if token
        not in {
            "comics",
            "comic",
            "editorial",
            "ediciones",
            "espana",
            "spain",
            "s",
            "a",
        }
    ]
    publisher_short = publisher_words[0] if publisher_words else ""

    queries = []

    def add(parts):
        query = " ".join(str(part) for part in parts if part).strip()
        if query and query not in queries:
            queries.append(query)

    # Prefer a compact title + year + publisher query when the compact form
    # differs from split tokens: Tebeosfera often stores "Spider-Man" as
    # "SPIDERMAN (2016, PANINI)" and requires all query terms to match.
    if compact_words != tokens and start_year:
        add([compact_words[0], start_year, publisher_short])
    if tokens:
        add(tokens)
    if compact_words:
        if start_year:
            add([compact_words[0], start_year, publisher_short])
            add(compact_words[:2])
        if compact_words != tokens:
            add(compact_words)
        if start_year and publisher_short:
            add([compact_words[0], publisher_short])
        elif len(compact_words) > 2:
            add(compact_words[1:3])
    if publisher:
        add([*tokens[:2], publisher_short])
    return queries[:6]


def _tebeosfera_series_identity(media_id, hints, fallback_number=None):
    """Return a stable series slug and delivery number for a search row."""
    media_id = str(media_id or "")
    match = re.match(r"^(?P<prefix>.+?)[_-](?P<number>\d+)$", media_id)
    series_key = match.group("prefix") if match else media_id
    number = None
    if match:
        try:
            number = int(match.group("number"))
        except ValueError:
            number = None
    if number is None:
        raw_number = identifiers.normalize_issue_number(
            hints.get("collection_number") or fallback_number or "",
        )
        if raw_number.isdigit():
            number = int(raw_number)
    return series_key, number


def _spanish_title_case(text):
    words = []
    sentence_start = True
    for word in str(text or "").split():
        prefix_match = re.match(r"^([^\w]*)", word)
        prefix = prefix_match.group(1) if prefix_match else ""
        core = word[len(prefix):]
        if core and core[0].isalpha():
            lowered = core.lower()
            if sentence_start or lowered.strip(".,;:!?()") not in _SPANISH_TITLE_SMALL_WORDS:
                core = core[:1].upper() + core[1:].lower()
            else:
                core = lowered
        rendered = prefix + core
        words.append(rendered)
        sentence_start = bool(re.search(r"[.!?;:]\s*$", rendered))
    return " ".join(words)


def _tebeosfera_issue_display_title(row_title, fallback=""):
    text = str(row_title or "").strip()
    match = re.search(r"\s+:\s+(.+)$", text)
    title = match.group(1).strip() if match else text
    return _spanish_title_case(title) or fallback


def _enrich_missing_issues_from_tebeosfera(
    collection,
    *,
    missing_numbers,
    collection_title,
    publisher="",
    start_year=None,
    end_year=None,
    total_issues=None,
):
    """Fill missing numeric slots from Tebeosfera's public search results.

    Tebeosfera search returns every issue row of every matching series, so we
    group rows by their catalog series slug and pick the series that covers the
    most missing numbers (tie-broken by total coverage and title relevance).
    This avoids mixing a collection with same-title subseries or reprints.
    """
    if not missing_numbers:
        return set()
    from app.providers import tebeosfera

    missing_numbers = {int(number) for number in missing_numbers if str(number).isdigit()}
    if not missing_numbers:
        return set()
    total_limit = _positive_int(total_issues) or max(missing_numbers)

    normalized_title = identifiers.normalize_collection_title(collection_title)
    title_tokens = list(
        dict.fromkeys(
            token
            for token in normalized_title.split()
            if token not in _COLLECTION_QUERY_STOPWORDS and len(token) > 1
        ),
    )
    if not title_tokens:
        title_tokens = list(
            dict.fromkeys(
                token for token in normalized_title.split() if len(token) > 1
            ),
        )
    match_tokens = list(dict.fromkeys([*title_tokens, normalized_title.replace(" ", "")]))
    match_tokens = [token for token in match_tokens if token]

    groups = {}
    seen_media_ids = set()
    allowed_years = {
        int(year)
        for year in (start_year, end_year)
        if year is not None and str(year).isdigit()
    }

    def group_score(group):
        numbers = set(group["rows"])
        covered_missing = len(numbers & missing_numbers)
        total_covered = len(numbers)
        return (
            1 if group["year_match"] else 0,
            covered_missing,
            total_covered,
            group["publisher_match"],
            group["title_hits"],
        )

    def group_eligible(group):
        if allowed_years and group["years"] and not group["year_match"]:
            return False
        return bool(group["rows"])

    def best_group():
        eligible = [group for group in groups.values() if group_eligible(group)]
        if not eligible:
            return None
        return max(eligible, key=group_score)

    queries = _tebeosfera_query_terms(
        collection_title,
        publisher,
        start_year,
    )
    for query in queries:
        for page in range(1, 5):
            rows = []
            for attempt in range(2):
                try:
                    rows, _total = tebeosfera._search_rows(
                        query,
                        page,
                        results_per_page=100,
                    )
                    break
                except Exception:
                    if attempt == 0:
                        continue
                    logger.warning(
                        "Tebeosfera collection enrichment failed for query=%s",
                        query,
                        exc_info=True,
                    )
                    rows = []
            if not rows:
                break
            for row in rows:
                media_id = str(row.get("media_id") or "")
                if not media_id or media_id in seen_media_ids:
                    continue
                seen_media_ids.add(media_id)
                hints = tebeosfera._parse_title_hints(
                    row.get("title", ""),
                    media_id,
                )
                series_key, number = _tebeosfera_series_identity(
                    media_id,
                    hints,
                )
                if series_key is None or number is None:
                    continue
                if not 1 <= number <= total_limit:
                    continue
                row_norm = identifiers.normalize_text(row.get("title"))
                title_hits = sum(
                    1
                    for token in match_tokens
                    if token and token in row_norm
                )
                if match_tokens and title_hits == 0:
                    continue
                group = groups.setdefault(
                    series_key,
                    {
                        "rows": {},
                        "title_hits": 0,
                        "publisher_match": 0,
                        "year_match": 0,
                        "years": set(),
                    },
                )
                group["rows"].setdefault(number, row)
                group["title_hits"] = max(group["title_hits"], title_hits)
                row_publisher = identifiers.publisher_key(hints.get("publisher"))
                if row_publisher and row_publisher == identifiers.publisher_key(
                    publisher,
                ):
                    group["publisher_match"] = 1
                hint_year = hints.get("year")
                try:
                    parsed_year = int(hint_year) if hint_year else None
                except (TypeError, ValueError):
                    parsed_year = None
                if parsed_year:
                    group["years"].add(parsed_year)
                    if allowed_years and parsed_year in allowed_years:
                        group["year_match"] = 1
            if len(rows) < 100:
                break
        winner = best_group()
        if winner and missing_numbers <= set(winner["rows"]):
            break

    winner = best_group()
    if not winner or not (set(winner["rows"]) & missing_numbers):
        return set()
    enriched = set()
    for number in sorted(set(winner["rows"]) & missing_numbers):
        row = winner["rows"][number]
        display_title = _tebeosfera_issue_display_title(
            row.get("title", ""),
            fallback=f"{collection_title} #{number}",
        )
        image = str(row.get("image") or "")
        if image == settings.IMG_NONE:
            image = ""
        upsert_collection_issue(
            collection,
            str(number),
            title=display_title,
            image=image,
            source="tebeosfera",
            source_id=str(row.get("media_id") or ""),
            source_url=(
                f"https://www.tebeosfera.com/numeros/{row.get('media_id')}.html"
                if row.get("media_id")
                else ""
            ),
            metadata={
                "whakoom": {"placeholder": False},
                "tebeosfera": {
                    "media_id": row.get("media_id", ""),
                    "title": row.get("title", ""),
                },
            },
        )
        enriched.add(number)
    return enriched


@transaction.atomic
def import_whakoom_collection(user, url_or_id):
    """Import one Whakoom edition URL/id into a shared editorial collection."""
    from app.providers import whakoom

    parsed = whakoom.fetch_edition(url_or_id)
    collection = find_or_create_collection(
        title=parsed["title"],
        publisher=parsed.get("publisher", ""),
        start_year=parsed.get("start_year"),
        end_year=parsed.get("end_year"),
        total_issues=parsed.get("total_issues"),
        kind=EditorialCollection.Kind.EDITION,
        media_type=MediaTypes.COMIC.value,
        language=parsed.get("language") or "es",
        format=parsed.get("format", ""),
        binding=parsed.get("binding", ""),
        description=parsed.get("description", ""),
        image=parsed.get("image", ""),
        source="whakoom",
        source_id=parsed["source_id"],
        source_url=parsed["source_url"],
        external_ids={"whakoom_edition": parsed["source_id"]},
        metadata={"whakoom": parsed.get("metadata") or {}},
        created_by=user if getattr(user, "is_authenticated", False) else None,
    )
    existing_real_numbers = set()
    for existing in collection.issues.all():
        metadata = existing.metadata or {}
        is_placeholder = bool(
            (metadata.get("whakoom") or {}).get("placeholder"),
        ) or str(existing.source_id or "").startswith("placeholder:")
        if not is_placeholder and existing.number:
            existing_real_numbers.add(existing.number)

    imported = 0
    seen_numbers = set()
    for issue in parsed.get("issues") or []:
        upsert_collection_issue(
            collection,
            issue.get("number", ""),
            title=issue.get("title", ""),
            image=issue.get("image", ""),
            published_at=issue.get("published_at"),
            source="whakoom",
            source_id=issue.get("source_id", ""),
            source_url=issue.get("source_url", ""),
            metadata={"whakoom": issue.get("metadata") or {}},
        )
        seen_numbers.add(identifiers.normalize_issue_number(issue.get("number")))
        imported += 1

    # The public Whakoom page often shows only the first page of a long line
    # while still stating the total ("21 cómics"). First enrich the missing
    # numbers from Tebeosfera's public search results (which include covers),
    # then keep any remaining gaps as unowned slots so the missing list is complete.
    parsed_total = _positive_int(parsed.get("total_issues"))
    numeric_numbers = []
    if parsed_total and seen_numbers and all(
        str(number).isdigit() for number in seen_numbers
    ):
        numeric_numbers = [int(number) for number in seen_numbers]
        if (
            len(numeric_numbers) < parsed_total
            and min(numeric_numbers) >= 1
            and max(numeric_numbers) <= parsed_total
        ):
            missing_numbers = [
                number
                for number in range(1, parsed_total + 1)
                if str(number) not in seen_numbers
                and str(number) not in existing_real_numbers
            ]
            enriched_numbers = _enrich_missing_issues_from_tebeosfera(
                collection,
                missing_numbers=missing_numbers,
                collection_title=collection.title,
                publisher=collection.publisher,
                start_year=collection.start_year,
                end_year=collection.end_year,
                total_issues=parsed_total,
            )
            seen_numbers.update(str(number) for number in enriched_numbers)
            for number in missing_numbers:
                if str(number) in seen_numbers or str(number) in existing_real_numbers:
                    continue
                upsert_collection_issue(
                    collection,
                    str(number),
                    title=f"{collection.title} #{number}",
                    source="whakoom",
                    source_id=f"placeholder:{number}",
                    metadata={"whakoom": {"placeholder": True}},
                )

    matches = match_items_for_collection(collection, apply=True)
    marked = sync_ownership_from_linked_items(user, collection)
    current_total = collection.issues.count()
    collection.total_issues = max(
        parsed_total or 0,
        collection.total_issues or 0,
        current_total,
    )
    collection.last_synced_at = timezone.now()
    collection.sync_error = ""
    collection.save(
        update_fields=["total_issues", "last_synced_at", "sync_error"],
    )
    ensure_collection_item(collection)
    return {
        "collection": collection,
        "imported": imported,
        "linked": len(matches),
        "owned": marked,
    }


def refresh_editorial_collection(collection, user=None):
    """Refresh one collection from its source, preserving ownership and edits."""
    if collection.source != "whakoom":
        msg = "Solo las colecciones importadas de Whakoom se pueden actualizar automáticamente."
        raise ValueError(msg)
    target = (
        collection.source_url
        or (collection.external_ids or {}).get("whakoom_edition")
        or collection.source_id
    )
    if not target:
        msg = "La colección no tiene una URL o identificador de origen."
        raise ValueError(msg)
    before_count = collection.issues.count()
    try:
        result = import_whakoom_collection(user, target)
    except Exception as error:
        collection.sync_error = str(error)[:1000]
        collection.save(update_fields=["sync_error"])
        raise
    result["new_issues"] = max(
        result["collection"].issues.count() - before_count,
        0,
    )
    return result


def refresh_due_collections(now=None, *, min_interval_hours=6, limit=100):
    """Refresh enabled Whakoom collections whose last sync is old enough."""
    now = now or timezone.now()
    cutoff = now - timedelta(hours=min_interval_hours)
    stats = {"refreshed": 0, "skipped": 0, "failed": 0, "new_issues": 0}
    queryset = (
        EditorialCollection.objects.filter(
            source="whakoom",
            sync_enabled=True,
        )
        .exclude(source_url="")
        .order_by("id")
    )
    processed = 0
    for collection in queryset.iterator():
        if processed >= limit:
            break
        if collection.last_synced_at and collection.last_synced_at > cutoff:
            stats["skipped"] += 1
            continue
        processed += 1
        try:
            result = refresh_editorial_collection(collection)
        except Exception:
            logger.warning(
                "Editorial collection refresh failed for %s",
                collection.pk,
                exc_info=True,
            )
            stats["failed"] += 1
            continue
        stats["refreshed"] += 1
        stats["new_issues"] += result.get("new_issues", 0)
    return stats


def bulk_assign_items(
    user,
    items,
    collection,
    *,
    start_number="",
    step=1,
    numbers=None,
):
    """Assign selected items to one collection with sequential or explicit numbers."""
    items = [
        item
        for item in items
        if item is not None and item.media_type in SUPPORTED_MEDIA_TYPES
    ]
    try:
        step_value = int(step or 1)
    except (TypeError, ValueError):
        step_value = 1
    step_value = max(step_value, 1)

    explicit_numbers = []
    if numbers:
        if isinstance(numbers, str):
            explicit_numbers = [
                identifiers.normalize_issue_number(part)
                for part in numbers.replace("\n", ",").split(",")
                if part.strip()
            ]
        else:
            explicit_numbers = [
                identifiers.normalize_issue_number(part) for part in numbers
            ]

    if start_number in (None, ""):
        start_number = next_collection_number(collection)
    try:
        current = int(str(start_number).strip().lstrip("#"))
    except (TypeError, ValueError):
        current = None

    result = {"updated": 0, "skipped": 0, "issues": []}
    for index, item in enumerate(items):
        if index < len(explicit_numbers) and explicit_numbers[index]:
            number = explicit_numbers[index]
        elif current is not None:
            number = str(current)
            current += step_value
        else:
            number = next_collection_number(collection)
        try:
            issue = assign_item_to_collection(item, collection, number)
        except Exception:
            logger.exception(
                "Bulk collection assignment failed for item_id=%s collection_id=%s",
                item.pk,
                collection.pk,
            )
            result["skipped"] += 1
            continue
        result["updated"] += 1
        result["issues"].append(issue)
    if collection.total_issues != collection.issues.count():
        collection.total_issues = collection.issues.count()
        collection.save(update_fields=["total_issues"])
    return result


def collection_listing(user, query="", limit=100):
    """Return collection rows with per-user ownership counts for the list page."""
    parsed = parse_collection_query(query)
    rows = search_collections(user, parsed, media_type=None, limit=limit)
    return rows
