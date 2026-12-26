"""Public sample websites (/mfano/<id>/) and the admin-only template preview."""

from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.db.models import F

from . import sites
from .models import LeadSite, SiteTemplate


def _respond(result):
    if result is None:
        raise Http404
    data, ctype = result
    resp = HttpResponse(data, content_type=ctype)
    resp["X-Robots-Tag"] = "noindex, nofollow"
    resp["Access-Control-Allow-Origin"] = "*"      # sandboxed pages have an opaque origin
    resp["Cache-Control"] = "public, max-age=300"
    if ctype.startswith("text/html"):
        resp["Content-Security-Policy"] = sites.SANDBOX_CSP
        resp["Cache-Control"] = "no-cache"
    return resp


def site_page(request, site_id, asset=""):
    site = get_object_or_404(LeadSite.objects.select_related("lead", "template"), pk=site_id)
    if site.lead.opted_out:
        raise Http404
    result = sites.render(site, asset)
    if not asset or asset.endswith((".html", ".htm")):
        LeadSite.objects.filter(pk=site.pk).update(view_count=F("view_count") + 1,
                                                    last_viewed_at=timezone.now())
    return _respond(result)


def template_sample(request, template_id, asset=""):
    if not (request.user.is_authenticated and request.user.is_staff):
        raise Http404
    template = get_object_or_404(SiteTemplate, pk=template_id)
    return _respond(sites.render_sample(template, asset))
