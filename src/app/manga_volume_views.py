from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from app import helpers
from app.forms import MangaVolumeTrackForm
from app.models import Item, Manga, MangaVolume, MediaTypes, Sources, Status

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
    MangaVolume.objects.update_or_create(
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
    return helpers.redirect_back(request)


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


def _volume_metadata_from_request(request):
    """Return normalized manga volume metadata from a GET/POST request."""
    return {
        "media_id": request.POST.get("media_id") or request.GET.get("media_id", ""),
        "source": request.POST.get("source")
        or request.GET.get("source", Sources.MAL.value),
        "media_title": request.POST.get("media_title")
        or request.GET.get("media_title", ""),
        "media_image": request.POST.get("media_image")
        or request.GET.get("media_image", ""),
        "edition": request.POST.get("edition") or request.GET.get("edition", ""),
        "edition_label": request.POST.get("edition_label")
        or request.GET.get("edition_label", ""),
        "number": request.POST.get("number") or request.GET.get("number", ""),
        "title": request.POST.get("title") or request.GET.get("title", ""),
        "image": request.POST.get("image") or request.GET.get("image", ""),
        "publisher": request.POST.get("publisher")
        or request.GET.get("publisher", ""),
        "isbn": request.POST.get("isbn") or request.GET.get("isbn", ""),
    }


@require_http_methods(["GET", "POST"])
def track_manga_volume(request):
    """Render and save the per-volume tracking modal for manga."""
    metadata = _volume_metadata_from_request(request)
    media_id = metadata["media_id"].strip()
    source = metadata["source"].strip() or Sources.MAL.value
    edition = metadata["edition"].strip()
    number_raw = str(metadata["number"]).strip()
    if not media_id or not edition or not number_raw.isdigit():
        return HttpResponseBadRequest(_("Invalid volume data"))
    number = int(number_raw)

    manga = (
        Manga.objects.filter(
            user=request.user,
            item__media_id=media_id,
            item__source=source,
            item__media_type=MediaTypes.MANGA.value,
        )
        .select_related("item")
        .first()
    )
    volume = (
        MangaVolume.objects.filter(
            manga=manga,
            edition=edition,
            number=number,
        ).first()
        if manga is not None
        else None
    )
    if volume is None:
        volume = MangaVolume(
            edition=edition,
            edition_label=metadata["edition_label"][:255],
            number=number,
            title=metadata["title"][:500]
            or f"{metadata['media_title'] or 'Manga'} #{number}",
            image=metadata["image"][:500],
            publisher=metadata["publisher"][:255],
            isbn=metadata["isbn"][:32],
        )

    if request.method == "POST":
        form = MangaVolumeTrackForm(request.POST, instance=volume)
        if form.is_valid():
            saved = form.save(commit=False)
            if manga is None:
                manga = _get_or_create_manga_for_volume(request)
            saved.manga = manga
            saved.edition = edition
            saved.edition_label = metadata["edition_label"][:255]
            saved.number = number
            saved.title = (
                metadata["title"][:500]
                or saved.title
                or f"{metadata['media_title'] or 'Manga'} #{number}"
            )
            if metadata["image"]:
                saved.image = metadata["image"][:500]
            if metadata["publisher"]:
                saved.publisher = metadata["publisher"][:255]
            if metadata["isbn"]:
                saved.isbn = metadata["isbn"][:32]
            saved.save()
            redirect_response = helpers.redirect_back(request)
            if request.headers.get("HX-Request") == "true":
                return HttpResponse(
                    status=204,
                    headers={"HX-Redirect": redirect_response.url},
                )
            return redirect_response
    else:
        form = MangaVolumeTrackForm(instance=volume)

    title = metadata["title"] or volume.title or f"Vol. {number}"
    return render(
        request,
        "app/components/manga_volume_track_modal.html",
        {
            "form": form,
            "metadata": metadata,
            "volume_title": title,
            "volume_number": number,
            "next_url": request.GET.get("next") or request.POST.get("next") or "",
        },
    )
