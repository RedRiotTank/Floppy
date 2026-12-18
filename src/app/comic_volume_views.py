from django.conf import settings
from django.http import HttpResponse, HttpResponseBadRequest
from django.template.loader import render_to_string
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from app import helpers, physical_ownership
from app.models import (
    Comic,
    ComicIssue,
    ComicIssueOwnership,
    Item,
    MediaTypes,
    Sources,
)
from app.ownership_fragments import normalized_ownership_counts, render_ownership_oob


@require_POST
def toggle_comic_issue_ownership(request):
    """Toggle physical ownership for one issue/tomo of a comic volume."""
    comic_media_id = request.POST.get("media_id", "").strip()
    issue_media_id = request.POST.get("issue_media_id", "").strip()
    source = request.POST.get("source", Sources.COMICVINE.value).strip()
    if not comic_media_id or not issue_media_id:
        return HttpResponseBadRequest(_("Invalid issue data"))

    comic_item, _created = Item.objects.get_or_create(
        media_id=comic_media_id,
        source=source,
        media_type=MediaTypes.COMIC.value,
        defaults={
            "title": request.POST.get("media_title", "").strip()[:500] or "Comic",
            "image": request.POST.get("media_image", "").strip()[:500]
            or settings.IMG_NONE,
            "library_media_type": MediaTypes.COMIC.value,
        },
    )
    physical_owned = request.POST.get("physical_owned", "").lower() in {
        "1",
        "true",
        "on",
        "yes",
    }
    ComicIssueOwnership.objects.update_or_create(
        user=request.user,
        comic_item=comic_item,
        issue_media_id=issue_media_id,
        defaults={
            "issue_number": request.POST.get("issue_number", "").strip()[:50],
            "title": request.POST.get("title", "").strip()[:500],
            "image": request.POST.get("image", "").strip()[:500],
            "physical_owned": physical_owned,
        },
    )
    issue_item = Item.objects.filter(
        media_id=issue_media_id,
        source=source,
        media_type=MediaTypes.COMIC_ISSUE.value,
    ).first()
    if issue_item is not None:
        ComicIssue.objects.filter(
            user=request.user,
            item=issue_item,
        ).update(physical_owned=physical_owned)

    comic_instance = Comic.objects.filter(
        user=request.user,
        item=comic_item,
    ).first()
    total_raw = request.POST.get("total_count", "").strip()
    total_count = int(total_raw) if total_raw.isdigit() else 0
    if comic_instance is not None and comic_instance.physical_total_count:
        total_count = comic_instance.physical_total_count
    owned_count = ComicIssueOwnership.objects.filter(
        user=request.user,
        comic_item=comic_item,
        physical_owned=True,
    ).count()
    owned_count, total_count, missing_count, _state = normalized_ownership_counts(
        owned_count,
        total_count,
    )
    if comic_instance is not None and total_count:
        physical_ownership.update_series_ownership(
            comic_instance,
            owned_count,
            total_count,
        )
    if request.headers.get("HX-Request") != "true":
        return helpers.redirect_back(request)

    image = request.POST.get("image", "").strip()
    episode = {
        "media_id": issue_media_id,
        "source": request.POST.get("source", Sources.COMICVINE.value),
        "media_type": MediaTypes.COMIC_ISSUE.value,
        "title": request.POST.get("title", "").strip(),
        "issue_number": request.POST.get("issue_number", "").strip(),
        "cover_date": request.POST.get("cover_date", "").strip(),
        "image": image,
        "image_large": request.POST.get("image_large", "").strip() or image,
        "physical_owned": physical_owned,
    }
    media = {
        "media_id": comic_media_id,
        "source": source,
        "title": request.POST.get("media_title", "").strip(),
        "image": request.POST.get("media_image", "").strip(),
    }
    card_html = render_to_string(
        "app/components/volume_card.html",
        {
            "volume_kind": "comic",
            "episode": episode,
            "media": media,
            "physical_total_count": total_count,
            "user": request.user,
            "request": request,
            "IMG_NONE": settings.IMG_NONE,
        },
        request=request,
    )
    return HttpResponse(
        card_html
        + render_ownership_oob(
            request,
            MediaTypes.COMIC.value,
            comic_instance,
            owned_count,
            total_count,
        ),
    )
