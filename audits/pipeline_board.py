"""The lead board: stages, and lead data shaped for the admin and for Manage."""

from __future__ import annotations

from django.conf import settings
from django.db.models import Prefetch, Q

from . import outreach as drafts
from .models import OvertureCandidate, Lead, Outreach, PipelineState
from .pipeline_actions import ACTIONS

# (key, Kiswahili label, statuses)
STAGES = [
    ("new", "Mpya", [Lead.Status.DISCOVERED]),
    ("report", "Ripoti tayari", [Lead.Status.AUDITED, Lead.Status.PREVIEW_READY]),
    ("drafted", "Rasimu tayari", [Lead.Status.DRAFTED]),
    ("sent", "Imetumwa", [Lead.Status.CONTACTED]),
    ("replied", "Amejibu", [Lead.Status.REPLIED, Lead.Status.NEGOTIATING]),
    ("won", "Tumepata kazi", [Lead.Status.WON]),
    ("closed", "Imefungwa", [Lead.Status.LOST, Lead.Status.REJECTED, Lead.Status.OPTED_OUT]),
]
STAGE_OF = {status: key for key, _, statuses in STAGES for status in statuses}

STATUS_SW = {
    Lead.Status.DISCOVERED: "Mpya, inasubiri ukaguzi",
    Lead.Status.AUDITED: "Ripoti tayari",
    Lead.Status.PREVIEW_READY: "Ripoti na mfano tayari",
    Lead.Status.DRAFTED: "Rasimu ya ujumbe tayari",
    Lead.Status.CONTACTED: "Ujumbe umetumwa",
    Lead.Status.REPLIED: "Amejibu",
    Lead.Status.NEGOTIATING: "Tunazungumza",
    Lead.Status.WON: "Tumepata kazi",
    Lead.Status.LOST: "Hakuna kazi",
    Lead.Status.REJECTED: "Si mteja wetu",
    Lead.Status.OPTED_OUT: "Ameomba tusimtumie tena",
}


def base_url() -> str:
    return getattr(settings, "PUBLIC_BASE_URL", "https://scan.jamiitek.co.tz").rstrip("/")


def _iso(v):
    return v.isoformat() if v else None


def message_dict(m: Outreach) -> dict:
    return {
        "id": m.pk,
        "channel": m.channel,
        "status": m.status,
        "to": m.to_address,
        "subject": m.subject,
        "body": m.body,
        "send_link": drafts.send_link(m) if m.status == Outreach.Status.DRAFT else "",
        "sent_at": _iso(m.sent_at),
        "created_at": _iso(m.created_at),
    }


def poster_url(lead: Lead) -> str:
    from .models import PitchPoster
    try:
        poster = lead.poster
    except PitchPoster.DoesNotExist:
        poster = None
    return f"{base_url()}/pitch/{poster.pk}.jpg" if poster else ""


def _site_own(lead: Lead) -> bool:
    """Is the sample site code William uploaded for this business only?"""
    from .sites import OWN_NOTE
    try:
        template = lead.site.template
    except Exception:
        return False
    return bool(template and template.note.startswith(OWN_NOTE))


def _site_url(lead: Lead) -> str:
    from .sites import site_url
    return site_url(lead)


def _ordered(lead: Lead):
    """Main channel first. When the number isn't on WhatsApp, email leads."""
    rank = ({"email": 0, "sms": 1, "whatsapp": 2} if lead.no_whatsapp
            else {"whatsapp": 0, "email": 1, "sms": 2})
    return sorted(lead.outreach.all(), key=lambda m: (rank.get(m.channel, 9), -m.pk))


def lead_card(lead: Lead) -> dict:
    return {
        "id": str(lead.id),
        "business_name": lead.business_name,
        "website": lead.website,
        "has_website": lead.has_website,
        "city": lead.city,
        "category": lead.category,
        "phone": lead.phone,
        "whatsapp": lead.whatsapp,
        "email": lead.email,
        "score": lead.latest_score,
        "opportunity": lead.opportunity,
        "status": lead.status,
        "status_sw": STATUS_SW.get(lead.status, lead.status),
        "stage": ("closed" if lead.status in REPORT_STATUSES and (lead.opportunity or 0) < LOW
                  and lead.opportunity is not None else STAGE_OF.get(lead.status, "closed")),
        "source": lead.source,
        "note": lead.pipeline_note,
        "opted_out": lead.opted_out,
        "messages": [message_dict(m) for m in _ordered(lead)],
        "no_whatsapp": lead.no_whatsapp,
        "poster_url": poster_url(lead),
        "site_url": _site_url(lead),
        "site_own": _site_own(lead),
        "updated_at": _iso(lead.updated_at),
    }


def lead_report(lead: Lead) -> dict:
    """Everything known about one lead - the full report for Manage."""
    data = lead_card(lead)
    audit = lead.latest_audit
    data.update({
        "address": lead.address,
        "latitude": lead.latitude,
        "longitude": lead.longitude,
        "map_link": (f"https://www.openstreetmap.org/{lead.osm_ref}" if lead.osm_ref else ""),
        "contacts": [{"name": c.name, "email": c.email, "phone": c.phone,
                      "whatsapp": c.whatsapp, "confidence": c.confidence}
                     for c in lead.contacts.all()],
        "audit": None,
        "actions": ACTIONS,
        "call_script": drafts.call_script(lead) if (lead.phone or lead.whatsapp) else "",
        # The business's own photos from its website, for its sample site.
        "photos": list(lead.photos or []),
    })
    if audit:
        findings = sorted((f for f in (audit.findings or []) if f.get("penalty", 0) > 0),
                          key=lambda f: -f.get("penalty", 0))
        data["audit"] = {
            "ok": audit.ok,
            "error": audit.error[:300],
            "url": audit.final_url or audit.requested_url,
            "page_title": audit.page_title,
            "overall": audit.overall,
            "grade": audit.grade,
            "headline": audit.headline,
            "scores": {"design": audit.score_design, "mobile": audit.score_mobile,
                       "speed": audit.score_speed, "seo": audit.score_seo,
                       "trust": audit.score_trust},
            "opportunity_label": audit.opportunity_label,
            "summary": audit.summary,
            "findings": findings,
            "pagespeed": audit.pagespeed,
            "created_at": _iso(audit.created_at),
        }
    return data


def _with_related(qs):
    return qs.prefetch_related(
        Prefetch("outreach", queryset=Outreach.objects.order_by("channel")),
    ).select_related("poster", "site", "site__template")


# Checked sites that are fine, or not worth a message, sit under "closed".
LOW = 45
REPORT_STATUSES = [Lead.Status.AUDITED, Lead.Status.PREVIEW_READY]


def _stage_filter(key, statuses):
    q = Q(status__in=statuses)
    if key == "report":
        q &= Q(opportunity__gte=LOW) | Q(opportunity__isnull=True)
    elif key == "closed":
        q |= Q(status__in=REPORT_STATUSES, opportunity__lt=LOW)
    return q


def overview(per_stage: int = 30) -> dict:
    stages = []
    for key, label, statuses in STAGES:
        base = Lead.objects.filter(_stage_filter(key, statuses))
        qs = _with_related(base)
        if key == "closed":
            qs = qs.order_by("-updated_at")
        else:
            qs = qs.order_by("-opportunity", "-updated_at")
        stages.append({
            "key": key,
            "label": label,
            "count": base.count(),
            "leads": [lead_card(x) for x in qs[:per_stage]],
        })
    state = PipelineState.load()
    from .engine import discovery
    total = len(discovery.plan(state.city_list(), state.group_list()))
    return {
        "stages": stages,
        "pipeline": {
            "enabled": state.enabled,
            "cities": state.city_list(),
            "groups": state.group_list(),
            "discover_per_day": state.discover_per_day,
            "discovered_today": state.discovered_today,
            "last_step_at": _iso(state.last_step_at),
            "next_search_at": _iso(state.next_search_at),
            "last_step_summary": state.last_step_summary,
            "last_error": state.last_error,
            "running": bool(state.locked_until),
            # How far the search has walked the map this round (one step = one
            # kind of business in one part of one city).
            "search_done": (state.cursor % total) if total else 0,
            "search_total": total,
            "osm_leads": Lead.objects.filter(source=Lead.Source.OSM).count(),
            "overture_leads": Lead.objects.filter(source=Lead.Source.OVERTURE).count(),
            "no_whatsapp": Lead.objects.filter(no_whatsapp=True).count(),
            "overture_waiting": OvertureCandidate.objects.filter(promoted=False).count(),
            "overture_release": state.overture_release,
            "overture_note": state.overture_note,
        },
        "attribution": ("Business listings (c) OpenStreetMap contributors, ODbL; "
                        "Overture Maps Foundation, CDLA Permissive 2.0."),
    }
