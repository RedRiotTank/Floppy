"""User-facing editorial collection pages and assignment endpoints."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from app import bulk_actions, helpers
from app.models import EditorialCollection, Item, MediaTypes
from app.services import editorial_collections as collections


def _safe_next(request):
    candidate = (
        request.POST.get("next")
        or request.POST.get("return_url")
        or request.GET.get("next")
        or ""
    ).strip()
    if candidate and url_has_allowed_host_and_scheme(
        candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return ""


def _collection_media_type_from_items(items):
    media_types = {item.media_type for item in items if item is not None}
    if media_types == {MediaTypes.BOOK.value}:
        return MediaTypes.BOOK.value
    return MediaTypes.COMIC.value


@login_required
@require_GET
def editorial_collections(request):
    """Browse imported/manual editorial collections."""
    query = (request.GET.get("q") or "").strip()
    rows = collections.collection_listing(request.user, query, limit=200)
    return render(
        request,
        "app/editorial_collections.html",
        {
            "query": query,
            "rows": rows,
            "page_title": _("Editorial collections"),
        },
    )


@login_required
@require_POST
def editorial_collection_import(request):
    """Import one Whakoom edition page into an editorial collection."""
    url = (request.POST.get("url") or request.POST.get("edition") or "").strip()
    try:
        result = collections.import_whakoom_collection(request.user, url)
    except ValueError as error:
        messages.error(request, str(error))
    except Exception as error:  # noqa: BLE001 - report scraper/network errors to the user
        messages.error(
            request,
            _("No se pudo importar la colección desde Whakoom: %(error)s")
            % {"error": error},
        )
    else:
        collection = result["collection"]
        messages.success(
            request,
            _(
                "Colección importada: %(title)s (%(imported)s tomos, "
                "%(linked)s enlazados, %(owned)s en propiedad)."
            )
            % {
                "title": collection.title,
                "imported": result["imported"],
                "linked": result["linked"],
                "owned": result["owned"],
            },
        )
        destination = collections.collection_detail_url(collection)
        if destination:
            return _redirect_safe(request, destination)
    return _redirect_safe(request, reverse("editorial_collections"))


@login_required
@require_POST
def editorial_collection_refresh(request):
    """Refresh one editorial collection from its Whakoom source."""
    collection_id = (request.POST.get("collection_id") or "").strip()
    if not collection_id.isdigit():
        messages.error(request, _("Colección no válida."))
        return _redirect_safe(request, reverse("editorial_collections"))
    collection = get_object_or_404(EditorialCollection, pk=int(collection_id))
    try:
        result = collections.refresh_editorial_collection(
            collection,
            request.user,
        )
    except Exception as error:  # noqa: BLE001 - show provider error, keep data
        messages.error(
            request,
            _("No se pudo actualizar la colección: %(error)s") % {"error": error},
        )
    else:
        updated = result["collection"]
        new_issues = result.get("new_issues", 0)
        messages.success(
            request,
            _(
                "Colección actualizada: %(title)s (%(total)s tomos"
                "%(new)s)."
            )
            % {
                "title": updated.title,
                "total": updated.issues.count(),
                "new": (
                    _(", %(count)s nuevos") % {"count": new_issues}
                    if new_issues
                    else ""
                ),
            },
        )
    return _redirect_back_safe(request)


@login_required
@require_POST
def editorial_collection_assign(request):
    """Attach or detach one loose item from a collection delivery slot."""
    item_id = (request.POST.get("item_id") or "").strip()
    item = get_object_or_404(Item, pk=item_id)
    action = (request.POST.get("action") or "assign").strip()
    collection_id = (request.POST.get("collection_id") or "").strip()

    try:
        if action == "unassign":
            collection = (
                EditorialCollection.objects.filter(pk=collection_id).first()
                if collection_id.isdigit()
                else None
            )
            removed = collections.unassign_item_from_collection(item, collection)
            messages.success(
                request,
                _("Item desvinculado de la colección editorial.")
                if removed
                else _("El item no estaba vinculado a ninguna colección."),
            )
        else:
            title = (request.POST.get("collection_title") or "").strip()
            publisher = (request.POST.get("publisher") or "").strip()
            start_year = (request.POST.get("start_year") or "").strip() or None
            number = (request.POST.get("number") or "").strip()
            legal_deposit = (request.POST.get("legal_deposit") or "").strip()
            if collection_id.isdigit():
                collection = get_object_or_404(
                    EditorialCollection,
                    pk=int(collection_id),
                )
            elif title:
                collection = collections.find_or_create_collection(
                    title=title,
                    publisher=publisher,
                    start_year=start_year,
                    media_type=(
                        item.media_type
                        if item.media_type in (MediaTypes.COMIC.value, MediaTypes.BOOK.value)
                        else MediaTypes.COMIC.value
                    ),
                    source="manual",
                    created_by=request.user,
                )
            else:
                messages.error(request, _("Indica una colección existente o un título nuevo."))
                return _redirect_back_safe(request)
            issue = collections.assign_item_to_collection(
                item,
                collection,
                number,
                legal_deposit=legal_deposit,
            )
            messages.success(
                request,
                _("Item asignado a %(collection)s #%(number)s.")
                % {"collection": collection.title, "number": issue.number},
            )
    except Exception as error:  # noqa: BLE001 - show a readable validation error
        messages.error(request, str(error))
    return _redirect_back_safe(request)


@login_required
@require_POST
def bulk_editorial_collection_assign(request):
    """Assign selected items to one editorial collection."""
    item_ids = bulk_actions.posted_item_ids(request.POST)
    if not item_ids:
        return JsonResponse(
            {"success": False, "error": "At least one item is required."},
            status=400,
        )
    items_by_id = Item.objects.in_bulk(item_ids)
    items = [items_by_id[item_id] for item_id in item_ids if item_id in items_by_id]
    if not items:
        return JsonResponse(
            {"success": False, "error": "No valid items were selected."},
            status=400,
        )
    collection_id = (request.POST.get("collection_id") or "").strip()
    title = (request.POST.get("collection_title") or "").strip()
    publisher = (request.POST.get("publisher") or "").strip()
    start_year = (request.POST.get("start_year") or "").strip() or None
    try:
        with transaction.atomic():
            if collection_id.isdigit():
                collection = EditorialCollection.objects.get(pk=int(collection_id))
            elif title:
                collection = collections.find_or_create_collection(
                    title=title,
                    publisher=publisher,
                    start_year=start_year,
                    media_type=_collection_media_type_from_items(items),
                    source="manual",
                    created_by=request.user,
                )
            else:
                return JsonResponse(
                    {"success": False, "error": "Choose or name a collection."},
                    status=400,
                )
            result = collections.bulk_assign_items(
                request.user,
                items,
                collection,
                start_number=request.POST.get("start_number", ""),
                step=request.POST.get("step", "1"),
                numbers=request.POST.get("numbers", ""),
            )
    except Exception as error:  # noqa: BLE001 - JSON error for the toolbar
        return JsonResponse({"success": False, "error": str(error)}, status=400)
    message = (
        f"Assigned {result['updated']} item(s) to {collection.title}."
        + (f" {result['skipped']} skipped." if result["skipped"] else "")
    )
    return JsonResponse(
        {
            "success": True,
            "message": message,
            "updated": result["updated"],
            "skipped": result["skipped"],
            "collection_id": collection.pk,
            "collection_url": collections.collection_detail_url(collection),
        },
    )


def _redirect(url):
    from django.shortcuts import redirect

    return redirect(url)


def _redirect_safe(request, default_url):
    destination = _safe_next(request) or default_url
    return _redirect(destination)


def _redirect_back_safe(request):
    destination = _safe_next(request)
    if destination:
        return _redirect(destination)
    return helpers.redirect_back(request)
