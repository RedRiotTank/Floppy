import logging

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ObjectDoesNotExist
from django.http import Http404, JsonResponse
from django.views.decorators.http import require_POST

from app import helpers
from app.models import BasicMedia

logger = logging.getLogger(__name__)


@login_required
@require_POST
def update_physical_ownership(request, media_type, instance_id):
    """Update whether the user physically owns a media entry."""
    try:
        media = BasicMedia.objects.get_media(request.user, media_type, instance_id)
    except ObjectDoesNotExist as error:
        raise Http404 from error

    if not request.user.is_physical_tracking_enabled(media_type):
        return JsonResponse(
            {
                "success": False,
                "error": "Physical ownership tracking is disabled for this media type.",
            },
            status=400,
        )

    physical_owned = request.POST.get("physical_owned", "").lower() in {
        "1",
        "true",
        "on",
        "yes",
    }
    media.physical_owned = physical_owned
    media.save(update_fields=["physical_owned"])
    logger.info(
        "%s physical ownership updated to %s",
        media,
        physical_owned,
    )

    if request.headers.get("HX-Request"):
        return helpers.redirect_back(request)
    if "application/json" in request.headers.get("Accept", ""):
        return JsonResponse(
            {
                "success": True,
                "physical_owned": physical_owned,
            },
        )
    return helpers.redirect_back(request)
