"""Read-only admin data for JamiiTek's Manage dashboard.

JamiiTek's server calls GET /api/admin/summary/ with the header
``X-Admin-Key: <JAMIITEK_ADMIN_KEY>`` and shows the result inside Manage.
One request returns everything the Manage page needs, so a sleeping Render
service only has to wake once.

The key lives in the environment of both services and never reaches a browser.
When JAMIITEK_ADMIN_KEY is not set the endpoint answers 404, so a fresh deploy
exposes nothing. Nothing here writes to the database.
"""

from __future__ import annotations

import hmac
from datetime import timedelta

from django.conf import settings
from django.db.models import Avg, Count
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .models import Audit, Contact, Lead

RECENT = 25


def _authorised(request) -> bool:
    expected = getattr(settings, "JAMIITEK_ADMIN_KEY", "")
    if not expected:
        raise Http404
    given = request.headers.get("X-Admin-Key", "")
    return bool(given) and hmac.compare_digest(given.encode(), expected.encode())


def _iso(value):
    return value.isoformat() if value else None


def _contact(c: Contact) -> dict:
    return {
        "name": c.name,
        "email": c.email,
        "phone": c.phone,
        "whatsapp": c.whatsapp,
        "confidence": c.confidence,
        "created_at": _iso(c.created_at),
    }


def _lead(lead: Lead) -> dict:
    return {
        "id": str(lead.id),
        "business_name": lead.business_name,
        "website": lead.website,
        "city": lead.city,
        "industry": lead.industry,
        "status": lead.status,
        "source": lead.source,
        "score": lead.latest_score,
        "opportunity": lead.opportunity,
        "contacts": [_contact(c) for c in lead.contacts.all()],
        "created_at": _iso(lead.created_at),
        "updated_at": _iso(lead.updated_at),
    }


def _audit(a: Audit) -> dict:
    return {
        "id": str(a.id),
        "url": a.final_url or a.requested_url,
        "business_name": a.lead.business_name if a.lead_id else "",
        "ok": a.ok,
        "error": a.error[:200] if a.error else "",
        "depth": a.depth,
        "score": a.overall,
        "grade": a.grade,
        "opportunity": a.opportunity,
        "critical": a.critical_count,
        "left_contact": bool(a.captured_email),
        "created_at": _iso(a.created_at),
    }


@require_GET
@never_cache
def admin_summary(request):
    if not _authorised(request):
        return JsonResponse({"error": "forbidden"}, status=403)

    now = timezone.now()
    week = now - timedelta(days=7)
    day = now - timedelta(days=1)

    by_status = dict(Lead.objects.values_list("status").annotate(n=Count("id")))
    by_source = dict(Lead.objects.values_list("source").annotate(n=Count("id")))

    leads_with_contact = (
        Lead.objects.filter(contacts__isnull=False).distinct()
        .prefetch_related("contacts").order_by("-updated_at")[:RECENT]
    )
    top_leads = (
        Lead.objects.exclude(opportunity=None).prefetch_related("contacts")
        .order_by("-opportunity", "-updated_at")[:RECENT]
    )
    audits = Audit.objects.select_related("lead").order_by("-created_at")[:RECENT]

    return JsonResponse({
        "service": "leadscout",
        "generated_at": now.isoformat(),
        "stats": {
            "leads": Lead.objects.count(),
            "leads_7d": Lead.objects.filter(created_at__gte=week).count(),
            "hot_leads": Lead.objects.filter(opportunity__gte=75).count(),
            "contacts": Contact.objects.count(),
            "contacts_7d": Contact.objects.filter(created_at__gte=week).count(),
            "audits": Audit.objects.count(),
            "audits_24h": Audit.objects.filter(created_at__gte=day).count(),
            "audits_7d": Audit.objects.filter(created_at__gte=week).count(),
            "audits_failed_7d": Audit.objects.filter(created_at__gte=week, ok=False).count(),
            "avg_score": Lead.objects.exclude(latest_score=None)
                                     .aggregate(a=Avg("latest_score"))["a"],
            "by_status": by_status,
            "by_source": by_source,
        },
        "leads_with_contact": [_lead(x) for x in leads_with_contact],
        "top_leads": [_lead(x) for x in top_leads],
        "recent_audits": [_audit(x) for x in audits],
    })
