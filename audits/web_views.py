"""
The scan.jamiitek.co.tz website: one fast public page and two JSON endpoints.

Visitors never need an account. What they get for free is deliberately a
slice of the report (see FREE_ISSUES); the full report opens when they leave
a name and a WhatsApp number or an email, which is stored as a confirmed
contact on the lead. Login exists only for the admin.

The older /api/scan/ endpoint is left exactly as it was, because JamiiTek's
own server proxies to it.

Speed notes
- The page itself touches no database, no session and no CSRF token, so it
  renders in a few milliseconds and can be cached by the browser (and by a
  CDN in front of it, if one is switched on).
- The two endpoints are csrf_exempt on purpose: they do not use the session
  or act as any logged-in user, so there is nothing for CSRF to protect.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import cache_control
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.gzip import gzip_page
from django.views.decorators.http import require_POST, require_safe

from . import evidence_jobs
from .engine import ai_notes
from .engine.heuristics import Finding
from .engine.scorer import score as score_findings
from .models import Audit, Contact, Evidence, Lead
from .services import client_ip, rate_limit_ok, recent_audit, run_and_store

logger = logging.getLogger(__name__)

# How much of the report a visitor sees before leaving their details.
# Free: the overall score, the five sub-scores, the headline, and the titles
# of this many top issues. Locked: every other issue, the evidence and the
# fix for each one, and the written summary.
FREE_ISSUES = getattr(settings, "SCAN_FREE_ISSUES", 3)

# An unlock must refer to a scan made recently, so an old audit id can't be
# replayed forever.
UNLOCK_WINDOW = timedelta(hours=24)
UNLOCK_LIMIT_PER_HOUR = getattr(settings, "SCAN_UNLOCK_LIMIT_PER_HOUR", 10)

SEVERITY_ORDER = {"critical": 0, "major": 1, "minor": 2}

# Photo evidence: how many marked spots on the phone photo explain themselves
# for free. The rest show as numbered pins whose captions open with the full
# report, so the photo itself is the hook.
FREE_MARKS = getattr(settings, "SCAN_FREE_MARKS", 2)
_UNLOCK_SALT = "scan.unlock"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _body(request) -> dict:
    try:
        data = json.loads(request.body or b"{}")
    except (ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _error(message: str, status: int = 400) -> JsonResponse:
    return JsonResponse({"error": message}, status=status)


def _issues(audit: Audit) -> list[dict]:
    """Penalised findings, worst first."""
    items = [f for f in (audit.findings or []) if f.get("penalty", 0) > 0]
    items.sort(key=lambda f: (SEVERITY_ORDER.get(f.get("severity"), 3),
                              -(f.get("penalty") or 0)))
    return items


def _scores(audit: Audit) -> dict:
    return {
        "design": audit.score_design,
        "mobile": audit.score_mobile,
        "speed": audit.score_speed,
        "seo": audit.score_seo,
        "trust": audit.score_trust,
    }


def teaser(audit: Audit) -> dict:
    """The free part of a report."""
    issues = _issues(audit)
    return {
        "id": str(audit.id),
        "final_url": audit.final_url,
        "overall": audit.overall,
        "grade": audit.grade,
        "headline": audit.headline,
        "scores": _scores(audit),
        "issues": [{"code": f.get("code"), "severity": f.get("severity"),
                    "title": f.get("title")}
                   for f in issues[:FREE_ISSUES]],
        "issue_count": len(issues),
        "locked_count": max(0, len(issues) - FREE_ISSUES),
        "full": False,
        "evidence": evidence_payload(audit, full=False),
    }


def full_report(audit: Audit) -> dict:
    data = teaser(audit)
    data.update({
        "issues": [{k: f.get(k) for k in ("code", "severity", "title", "detail", "fix")}
                   for f in _issues(audit)],
        "locked_count": 0,
        "summary": audit.summary,
        "full": True,
        "evidence": evidence_payload(audit, full=True),
        # Lets the page keep polling for the photo with every caption shown,
        # when the visitor unlocks before the photo is ready.
        "key": signing.dumps(str(audit.id), salt=_UNLOCK_SALT),
    })
    return data


def _evidence_of(audit: Audit):
    try:
        return audit.evidence
    except Evidence.DoesNotExist:
        return None


def evidence_payload(audit: Audit, *, full: bool) -> dict | None:
    """The photo part of a report. Captions beyond FREE_MARKS are left out
    until the visitor unlocks, but the pins themselves are always shown."""
    ev = _evidence_of(audit)
    if ev is None:
        return None
    if ev.status == Evidence.Status.FAILED:
        # Our own short reason (e.g. "PageSpeed returned 429 ..."), never
        # anything from the scanned page; helps tell a missing key from a
        # page Google couldn't open.
        return {"status": ev.status, "reason": ev.error}
    if ev.status != Evidence.Status.READY:
        return {"status": ev.status}
    marks = []
    for m in ev.marks or []:
        open_ = full or m.get("n", 99) <= FREE_MARKS
        marks.append({
            "n": m.get("n"),
            "x": m.get("x"), "y": m.get("y"), "w": m.get("w"), "h": m.get("h"),
            "captions": m.get("captions") if open_ else [],
            "codes": m.get("codes") if open_ else [],
            "locked": not open_,
        })
    notes = ev.notes or []
    return {
        "status": ev.status,
        "image": f"/scan/evidence/{audit.id}/photo",
        "width": ev.width,
        "height": ev.height,
        "marks": marks,
        # Page-wide notes: the first one is free, like the first marks.
        "notes": [{"key": n.get("key"), "text": n.get("text"), "codes": n.get("codes", [])}
                  for n in (notes if full else notes[:1])],
        "locked_notes": 0 if full else max(0, len(notes) - 1),
    }


def _limit(key_prefix: str, ip: str, per_hour: int) -> bool:
    if not ip:
        return True
    key = f"{key_prefix}:{hashlib.sha256(ip.encode()).hexdigest()[:16]}"
    count = cache.get(key, 0)
    if count >= per_hour:
        return False
    cache.set(key, count + 1, timeout=3600)
    return True


def normalise_whatsapp(raw: str) -> str:
    """Return digits in international form (2557XXXXXXXX), or '' if invalid.
    A local Tanzanian number starting with 0 is assumed to be +255."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("0") and len(digits) == 10:
        digits = "255" + digits[1:]
    if len(digits) == 9 and digits[0] in "67":
        digits = "255" + digits
    return digits if 10 <= len(digits) <= 15 else ""


def _ensure_summary(audit: Audit) -> None:
    """Write the plain-language summary from the stored findings. No refetch:
    the scores are deterministic, so rebuilding the scorecard is free."""
    if audit.summary:
        return
    try:
        findings = [Finding(**{k: f.get(k, "") for k in
                               ("code", "bucket", "severity", "penalty",
                                "title", "detail", "fix")})
                    for f in (audit.findings or [])]
        card = score_findings(findings)
        audit.summary = ai_notes.write_summary(
            card, findings, business_name=audit.page_title)
        audit.save(update_fields=["summary"])
    except Exception:
        logger.exception("Could not write the summary for audit %s", audit.id)


def save_contact(audit: Audit, *, name: str, email: str, whatsapp: str):
    """The visitor typed these themselves after seeing their own score, so
    the contact is stored as confirmed, the same as the old email gate."""
    lead = audit.lead
    if lead is None:
        return None

    contact = None
    if email:
        contact = lead.contacts.filter(email__iexact=email).first()
    if contact is None and whatsapp:
        contact = lead.contacts.filter(whatsapp=whatsapp).first()

    if contact is None:
        contact = Contact.objects.create(
            lead=lead, name=name, email=email, whatsapp=whatsapp,
            confidence=Contact.Confidence.CONFIRMED,
            source_note="Scanned their own site on scan.jamiitek.co.tz and left these details",
        )
    else:
        changed = []
        for field, value in (("name", name), ("email", email), ("whatsapp", whatsapp)):
            if value and not getattr(contact, field):
                setattr(contact, field, value)
                changed.append(field)
        if contact.confidence != Contact.Confidence.CONFIRMED:
            contact.confidence = Contact.Confidence.CONFIRMED
            changed.append("confidence")
        if changed:
            contact.save(update_fields=changed)

    if lead.source != Lead.Source.SELF_SCAN:
        lead.source = Lead.Source.SELF_SCAN
        lead.save(update_fields=["source", "updated_at"])
    return contact


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------

@require_safe   # GET and HEAD: uptime monitors check with HEAD
@gzip_page   # safe here: the page holds no secret or token
@cache_control(public=True, max_age=300)
def home(request):
    return render(request, "audits/scan.html", {
        "contact_whatsapp": getattr(settings, "CONTACT_WHATSAPP", ""),
        "contact_email": getattr(settings, "CONTACT_EMAIL", ""),
        "contact_name": getattr(settings, "CONTACT_NAME", "JamiiTek"),
        "contact_phone_display": _pretty_phone(getattr(settings, "CONTACT_WHATSAPP", "")),
        "free_issues": FREE_ISSUES,
    })


def _pretty_phone(digits: str) -> str:
    """255750910158 -> +255 750 910 158, as jamiitek.com shows it."""
    d = re.sub(r"\D", "", digits or "")
    if len(d) == 12:
        return f"+{d[:3]} {d[3:6]} {d[6:9]} {d[9:]}"
    return f"+{d}" if d else ""


@csrf_exempt
@require_POST
def scan(request):
    data = _body(request)
    url = str(data.get("url") or "").strip()[:500]
    if not url:
        return _error("Type a website address first.")
    if data.get("company"):
        return _error("That scan didn't go through. Please try again.")

    ip = client_ip(request)
    cached = recent_audit(url)
    if cached:
        _start_evidence(cached)
        return JsonResponse(teaser(cached))

    if not rate_limit_ok(ip):
        return _error("That's a lot of scans. Please try again in an hour.", 429)

    try:
        audit = run_and_store(url, requester_ip=ip, source=Lead.Source.SELF_SCAN)
    except Exception:
        logger.exception("Scan failed unexpectedly for %s", url)
        return _error("Something broke on our side. Please try again in a moment.", 500)

    if not audit.ok:
        return _error(audit.error or "We couldn't open that website.")
    _start_evidence(audit)
    return JsonResponse(teaser(audit))


def _start_evidence(audit: Audit) -> None:
    """The photo must never cost the visitor their score."""
    try:
        evidence_jobs.start(audit)
    except Exception:
        logger.exception("Could not start photo evidence for audit %s", audit.id)


def _recent_audit_or_404(audit_id) -> Audit:
    audit = (Audit.objects.filter(id=audit_id, ok=True,
                                  created_at__gte=timezone.now() - UNLOCK_WINDOW)
             .select_related("evidence").first())
    if audit is None:
        raise Http404
    return audit


@require_safe
def evidence_status(request, audit_id):
    """Polled by the report page while Google takes the phone photo."""
    audit = _recent_audit_or_404(audit_id)
    full = False
    key = request.GET.get("key", "")
    if key:
        try:
            full = signing.loads(key, salt=_UNLOCK_SALT,
                                 max_age=UNLOCK_WINDOW.total_seconds()) == str(audit.id)
        except signing.BadSignature:
            full = False
    data = evidence_payload(audit, full=full) or {"status": "none"}
    res = JsonResponse(data)
    res["Cache-Control"] = "no-store"
    return res


@require_safe
def evidence_photo(request, audit_id):
    audit = _recent_audit_or_404(audit_id)
    ev = _evidence_of(audit)
    if ev is None or ev.status != Evidence.Status.READY or not ev.image:
        raise Http404
    res = HttpResponse(bytes(ev.image), content_type=ev.mime or "image/webp")
    # The photo for one audit never changes.
    res["Cache-Control"] = "public, max-age=86400, immutable"
    res["X-Content-Type-Options"] = "nosniff"
    return res


@csrf_exempt
@require_POST
def unlock(request):
    data = _body(request)
    if data.get("company"):
        return _error("That didn't go through. Please try again.")

    name = str(data.get("name") or "").strip()[:160]
    email = str(data.get("email") or "").strip()[:254]
    whatsapp_raw = str(data.get("whatsapp") or "").strip()[:40]

    if len(name) < 2:
        return _error("Please enter your name.")
    whatsapp = normalise_whatsapp(whatsapp_raw) if whatsapp_raw else ""
    if whatsapp_raw and not whatsapp:
        return _error("That WhatsApp number doesn't look right. Example: 0712 345 678")
    if email:
        try:
            validate_email(email)
        except ValidationError:
            return _error("That email address doesn't look right.")
    if not (email or whatsapp):
        return _error("Add a WhatsApp number or an email.")

    if not _limit("unlockrate", client_ip(request), UNLOCK_LIMIT_PER_HOUR):
        return _error("Too many requests. Please try again in an hour.", 429)

    audit = (Audit.objects.select_related("lead")
             .filter(id=data.get("id"), ok=True,
                     created_at__gte=timezone.now() - UNLOCK_WINDOW)
             .first() if _is_uuid(data.get("id")) else None)
    if audit is None:
        return _error("This report has expired. Please scan the website again.", 404)

    try:
        save_contact(audit, name=name, email=email, whatsapp=whatsapp)
    except Exception:
        # Saving a contact must never cost the visitor their report.
        logger.exception("Could not save contact for audit %s", audit.id)

    if email and not audit.captured_email:
        audit.captured_email = email
        audit.save(update_fields=["captured_email"])

    _ensure_summary(audit)
    return JsonResponse(full_report(audit))


def _is_uuid(value) -> bool:
    import uuid
    try:
        uuid.UUID(str(value))
        return True
    except (TypeError, ValueError):
        return False
