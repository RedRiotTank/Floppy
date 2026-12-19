from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.http import HttpResponse, HttpResponseBadRequest
from django.template.loader import render_to_string
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from app import helpers
from app.services import previous_entries
from app.models import Item, Manga, MangaVolume, MediaTypes, Sources, Status
from app.ownership_fragments import normalized_ownership_counts, render_ownership_oob

MAX_IMAGE_URL_LENGTH = 500


def _get_or_create_manga_for_volume(request):
    """Find or create the tracked manga referenced by a volume form."""
    media_id = request.POST.get("media_id", "").strip()
    source = request.POST.get("source", Sources.MAL.value).strip()
    item, _created = Item.objects.get_or_create(
        media_id=str(media_id),
        source=source,
        media_type=MediaTypes.MANGA.value,
        defaults={
            "title": request.POST.get("media_title", "").strip() or "Manga",
            "image": request.POST.get("media_image", "").strip() or settings.IMG_NONE,
        },
    )
    manga = Manga.objects.filter(user=request.user, item=item).first()
    if not manga:
        manga = Manga.objects.create(
            item=item,
            user=request.user,
            status=Status.PLANNING.value,
            notes="",
        )
    return manga


def _validated_image_override(request):
    """Return an image override value and whether the submitted URL is valid."""
    image_url = request.POST.get("image_url", "").strip()
    reset = request.POST.get("reset") == "1" or not image_url
    if reset:
        return "", True
    if len(image_url) > MAX_IMAGE_URL_LENGTH:
        messages.error(request, _("Image URL is too long."))
        return "", False
    try:
        URLValidator(schemes=["http", "https"])(image_url)
    except ValidationError:
        messages.error(request, _("Enter a valid image URL."))
        return "", False
    return image_url, True


@require_POST
def toggle_manga_volume(request):
    """Create or update physical ownership for a manga volume."""
    edition = request.POST.get("edition", "").strip()
    number_raw = request.POST.get("number", "").strip()
    media_id = request.POST.get("media_id", "").strip()
    if not edition or not number_raw.isdigit() or not media_id:
        return HttpResponseBadRequest(_("Invalid volume data"))

    manga = _get_or_create_manga_for_volume(request)
    physical_owned = request.POST.get("physical_owned", "").lower() in {
        "1",
        "true",
        "on",
        "yes",
    }
    volume, _created = MangaVolume.objects.update_or_create(
        manga=manga,
        edition=edition,
        number=int(number_raw),
        defaults={
            "edition_label": request.POST.get("edition_label", "")[:255],
            "title": request.POST.get("title", "")[:500],
            "image": request.POST.get("image", "")[:500],
            "publisher": request.POST.get("publisher", "")[:255],
            "isbn": request.POST.get("isbn", "")[:32],
            "physical_owned": physical_owned,
        },
    )
    marked_previous = 0
    previous_owned_count = None
    previous_total_count = None
    if (
        physical_owned
        and previous_entries.choice_from_request(request)
        == previous_entries.CHOICE_ALL
    ):
        (
            marked_previous,
            previous_owned_count,
            previous_total_count,
        ) = previous_entries.mark_previous_manga_volumes(
            request.user,
            request.POST,
            manga=manga,
        )
    if request.headers.get("HX-Request") != "true":
        return helpers.redirect_back(request)

    owned_count = MangaVolume.objects.filter(
        manga=manga,
        edition=edition,
        physical_owned=True,
    ).count()
    total_raw = request.POST.get("edition_total", "").strip()
    total_count = (
        int(total_raw)
        if total_raw.isdigit()
        else int(getattr(manga, "physical_total_count", 0) or 0)
    )
    if previous_owned_count is not None:
        owned_count = previous_owned_count
    if previous_total_count is not None:
        total_count = max(total_count, previous_total_count)
    owned_count, total_count, missing_count, _state = normalized_ownership_counts(
        owned_count,
        total_count or owned_count,
    )
    base_image = volume.image or settings.IMG_NONE
    volume_data = {
        "number": volume.number,
        "title": volume.title,
        "publisher": volume.publisher,
        "isbn": volume.isbn,
        "base_image": base_image,
        "custom_image": volume.image_override,
        "image": volume.image_override or base_image,
        "owned": volume.physical_owned,
    }
    edition_data = {
        "id": edition,
        "label": volume.edition_label or request.POST.get("edition_label", ""),
        "volume_count": total_count,
        "owned_count": owned_count,
        "missing_count": missing_count,
    }
    media = {
        "media_id": request.POST.get("media_id", ""),
        "source": request.POST.get("source", Sources.MAL.value),
        "title": request.POST.get("media_title", ""),
        "image": request.POST.get("media_image", ""),
    }
    card_html = render_to_string(
        "app/components/volume_card.html",
        {
            "volume_kind": "manga",
            "volume": volume_data,
            "media": media,
            "manga_selected_edition": edition_data,
            "user": request.user,
            "request": request,
            "IMG_NONE": settings.IMG_NONE,
        },
        request=request,
    )
    response = HttpResponse(
        card_html
        + render_ownership_oob(
            request,
            MediaTypes.MANGA.value,
            manga,
            owned_count,
            total_count,
        ),
    )
    if marked_previous:
        response["HX-Refresh"] = "true"
    return response


@require_POST
def update_manga_volume_image(request):
    """Set or clear a custom cover URL for a manga volume."""
    edition = request.POST.get("edition", "").strip()
    number_raw = request.POST.get("number", "").strip()
    media_id = request.POST.get("media_id", "").strip()
    if not edition or not number_raw.isdigit() or not media_id:
        return HttpResponseBadRequest(_("Invalid volume data"))

    image_override, valid = _validated_image_override(request)
    if not valid:
        return helpers.redirect_back(request)

    manga = _get_or_create_manga_for_volume(request)
    number = int(number_raw)
    edition_label = request.POST.get("edition_label", "")[:255]
    title = (
        request.POST.get("title", "")[:500]
        or request.POST.get("media_title", "")[:500]
        or f"Volume {number}"
    )
    volume, created = MangaVolume.objects.get_or_create(
        manga=manga,
        edition=edition,
        number=number,
        defaults={
            "edition_label": edition_label,
            "title": title,
            "image": request.POST.get("image", "")[:500],
            "publisher": request.POST.get("publisher", "")[:255],
            "isbn": request.POST.get("isbn", "")[:32],
        },
    )
    if not created:
        metadata_updates = {
            "edition_label": edition_label,
            "title": request.POST.get("title", "")[:500],
            "image": request.POST.get("image", "")[:500],
            "publisher": request.POST.get("publisher", "")[:255],
            "isbn": request.POST.get("isbn", "")[:32],
        }
        for field, value in metadata_updates.items():
            if value:
                setattr(volume, field, value)
    volume.image_override = image_override
    volume.save()
    messages.success(request, _("Volume cover updated."))
    return helpers.redirect_back(request)
