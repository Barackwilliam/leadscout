"""Lead pipeline API for JamiiTek Manage, plus the public poster link.

All endpoints except the poster need the header X-Admin-Key, the same key as
/api/admin/summary/. With JAMIITEK_ADMIN_KEY unset they answer 404.

  GET  /api/admin/pipeline/              board: stages, leads, drafts, status
  GET  /api/admin/leads/<id>/            full report for one lead
  POST /api/admin/leads/<id>/action/     {"action": ..., "outreach_id": ...}
  POST /api/admin/pipeline/run/          start one step now
  GET  /pitch/<id>.jpg                   sample poster (public, unguessable id)

Sending a message is never done here. "sent" only records that a person sent
the draft themselves.
"""

import json

from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import cache_control, never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST, require_safe

from . import lead_pipeline, pipeline_actions, pipeline_board
from .admin_api import _authorised
from .models import Lead, PitchPoster


def _forbidden():
    return JsonResponse({"error": "forbidden"}, status=403)


@require_GET
@never_cache
def pipeline_overview(request):
    if not _authorised(request):
        return _forbidden()
    return JsonResponse(pipeline_board.overview())


@require_GET
@never_cache
def lead_report(request, lead_id):
    if not _authorised(request):
        return _forbidden()
    lead = get_object_or_404(Lead, pk=lead_id)
    return JsonResponse(pipeline_board.lead_report(lead))


@csrf_exempt
@require_POST
@never_cache
def lead_action(request, lead_id):
    if not _authorised(request):
        return _forbidden()
    lead = get_object_or_404(Lead, pk=lead_id)
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        return JsonResponse({"error": "bad JSON"}, status=400)
    try:
        lead = pipeline_actions.apply(lead, str(data.get("action", "")),
                                      outreach_id=data.get("outreach_id"))
    except pipeline_actions.ActionError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(pipeline_board.lead_report(lead))


@csrf_exempt
@require_POST
@never_cache
def pipeline_run(request):
    if not _authorised(request):
        return _forbidden()
    lead_pipeline.start_now()
    return JsonResponse({"started": True}, status=202)


@require_safe
@cache_control(public=True, max_age=86400)
def pitch_poster(request, poster_id):
    poster = PitchPoster.objects.filter(pk=poster_id).first()
    if poster is None:
        raise Http404
    return HttpResponse(bytes(poster.image), content_type=poster.content_type)
