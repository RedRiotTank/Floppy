"""HTTP preview endpoint for the previous-entries confirmation prompt."""

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.views.decorators.http import require_POST

from app.services import previous_entries


@login_required
@require_POST
def preview(request):
    """Report whether marking this target should ask about earlier entries."""
    endpoint = request.POST.get("endpoint") or ""
    data = request.POST.dict()
    return JsonResponse(previous_entries.preview(request.user, endpoint, data))
