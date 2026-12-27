"""Website templates API for JamiiTek Manage (header X-Admin-Key, like the
pipeline API). William, Dec 27: "Iweke ndani ya Manage" - templates are
uploaded from Manage → Wateja instead of scan's admin.

  GET  /api/admin/templates/               list
  POST /api/admin/templates/               new: name, groups, active, zip (multipart)
  POST /api/admin/templates/<id>/          change: any of name, groups, active, zip
  POST /api/admin/templates/<id>/delete/   delete (sites made from it fall back to built-in)
  POST /api/admin/leads/<id>/site/         code for one business only: zip (multipart)
"""

from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from . import sites
from .admin_api import _authorised
from .models import Lead, LeadSite, SiteTemplate

GROUPS = ("hotels", "food", "health", "shops", "offices", "schools", "trades")


def _forbidden():
    return JsonResponse({"error": "forbidden"}, status=403)


def template_dict(t: SiteTemplate) -> dict:
    from .pipeline_board import base_url
    return {
        "id": str(t.pk), "name": t.name, "groups": t.groups, "active": t.active,
        "uses": t.uses, "files": t.files.count(), "note": t.note,
        "sample_url": f"{base_url()}/kiolezo/{t.pk}/",
        "created_at": t.created_at.isoformat(),
    }


def _clean_groups(raw: str) -> str:
    wanted = [g.strip().lower() for g in (raw or "").replace(";", ",").split(",") if g.strip()]
    if not wanted or "zote" in wanted or "all" in wanted:
        return "zote"
    bad = [g for g in wanted if g not in GROUPS]
    if bad:
        raise ValueError("makundi yasiyojulikana: " + ", ".join(bad))
    return ",".join(dict.fromkeys(wanted))


def _apply(t: SiteTemplate, request, creating: bool):
    post = request.POST
    if "name" in post or creating:
        name = (post.get("name") or "").strip()[:120]
        if not name:
            raise ValueError("weka jina la template")
        t.name = name
    if "groups" in post or creating:
        t.groups = _clean_groups(post.get("groups", ""))
    if "active" in post:
        t.active = post.get("active") in ("1", "true", "on", "yes")
    if "note" in post:
        t.note = (post.get("note") or "")[:255]
    upload = request.FILES.get("zip")
    if creating and not upload:
        raise ValueError("pakia zip ya template")
    files = sites.read_zip(upload.read()) if upload else None
    t.save()
    if files is not None:
        sites.save_files(t, files)


@csrf_exempt
@never_cache
def templates(request):
    if not _authorised(request):
        return _forbidden()
    if request.method == "GET":
        shared = SiteTemplate.objects.exclude(note__startswith=sites.OWN_NOTE)
        return JsonResponse({"templates": [template_dict(t) for t in shared],
                             "groups": list(GROUPS)})
    if request.method != "POST":
        return JsonResponse({"error": "method"}, status=405)
    t = SiteTemplate(active=True)
    try:
        _apply(t, request, creating=True)
    except (ValueError, sites.TemplateError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(template_dict(t), status=201)


@csrf_exempt
@require_POST
@never_cache
def template_change(request, template_id):
    if not _authorised(request):
        return _forbidden()
    t = get_object_or_404(SiteTemplate, pk=template_id)
    try:
        _apply(t, request, creating=False)
    except (ValueError, sites.TemplateError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(template_dict(t))


@csrf_exempt
@require_POST
@never_cache
def template_delete(request, template_id):
    if not _authorised(request):
        return _forbidden()
    t = get_object_or_404(SiteTemplate, pk=template_id)
    # Sites made from it keep their link and show the built-in page instead.
    LeadSite.objects.filter(template=t).update(source=LeadSite.Source.BUILTIN, template=None)
    t.delete()
    return JsonResponse({"deleted": True})


@csrf_exempt
@require_POST
@never_cache
def lead_site_upload(request, lead_id):
    """Upload code made for this one business as its sample site, then rebuild
    its unsent drafts so they carry it."""
    if not _authorised(request):
        return _forbidden()
    from . import pipeline_actions, pipeline_board
    lead = get_object_or_404(Lead, pk=lead_id)
    upload = request.FILES.get("zip")
    if upload is None:
        return JsonResponse({"error": "pakia zip ya tovuti ya biashara hii"}, status=400)
    try:
        files = sites.read_zip(upload.read())
    except sites.TemplateError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    sites.own_site(lead, files)
    pipeline_actions.redraft(lead)
    lead.refresh_from_db()
    return JsonResponse(pipeline_board.lead_report(lead))
