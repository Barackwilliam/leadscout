"""
Views for the JamiiTek side.

Copy into your jamiitek project (e.g. tools/views.py) and wire up urls.py.

Two audiences, deliberately separated:
  - scan_page / scan_run  → public, no auth, this is the lead magnet
  - dashboard / lead_detail → staff only, shows opportunity scores and
    outreach drafts that a visitor must never see
"""

import json
import logging

from django.contrib.admin.views.decorators import staff_member_required
from django.core.cache import cache
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from . import leadscout_client as ls

logger = logging.getLogger(__name__)

RATE_LIMIT_PER_HOUR = 10


def _client_ip(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "")


# --------------------------------------------------------------------------
# Public
# --------------------------------------------------------------------------

def scan_page(request):
    from django.conf import settings
    return render(request, "tools/scan.html", {
        "contact_whatsapp": getattr(settings, "CONTACT_WHATSAPP", "255750910158"),
        "contact_email": getattr(settings, "CONTACT_EMAIL", "info@jamiitek.com"),
        "contact_name": getattr(settings, "CONTACT_NAME", "JamiiTek"),
    })


@csrf_exempt          # public endpoint, no session, nothing to protect
@require_POST
def scan_run(request):
    """Proxy to LeadScout. Rate limited here as well as there - defence in
    depth, and it saves a round trip when someone is hammering the button."""
    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Enter a website address."}, status=400)

    url = (payload.get("url") or "").strip()
    if not url:
        return JsonResponse({"error": "Enter a website address."}, status=400)

    ip = _client_ip(request)
    key = f"jt-scan:{ip}"
    count = cache.get(key, 0)
    if count >= RATE_LIMIT_PER_HOUR:
        return JsonResponse(
            {"error": "That's a lot of checks. Try again in an hour."}, status=429
        )
    cache.set(key, count + 1, timeout=3600)

    try:
        data = ls.scan(url, email=(payload.get("email") or "").strip())
    except ls.LeadScoutError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except Exception:
        logger.exception("Scan proxy failed")
        return JsonResponse(
            {"error": "Something broke on our side. Try again in a moment."},
            status=500,
        )

    # Strip anything internal before it reaches a browser. The public
    # serializer already does this, but never rely on the other service
    # getting it right - this is the last gate before the visitor sees it.
    for private in ("opportunity", "opportunity_label", "outreach_draft"):
        data.pop(private, None)

    return JsonResponse(data)


# --------------------------------------------------------------------------
# Staff only
# --------------------------------------------------------------------------

@staff_member_required
def dashboard(request):
    context = {"error": None, "leads": [], "stats": {}}
    try:
        context["stats"] = ls.stats()
        context["leads"] = ls.leads(
            min_opportunity=request.GET.get("min_opportunity", 60),
            status=request.GET.get("status", ""),
            city=request.GET.get("city", ""),
            q=request.GET.get("q", ""),
        ).get("results", [])
    except Exception as exc:
        logger.exception("Dashboard fetch failed")
        context["error"] = f"Couldn't reach LeadScout: {exc.__class__.__name__}"
    return render(request, "tools/leadscout_dashboard.html", context)


@staff_member_required
def lead_detail(request, lead_id):
    context = {"lead": None, "error": None}
    try:
        context["lead"] = ls.lead(lead_id)
    except Exception as exc:
        logger.exception("Lead fetch failed")
        context["error"] = f"Couldn't load that lead: {exc.__class__.__name__}"
    return render(request, "tools/leadscout_lead.html", context)
