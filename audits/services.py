"""
The layer between the engine and the database.

Also where the abuse controls live. The public scanner is an open door on the
internet: without caching and rate limiting, one bored person with a script can
burn your whole Render instance in an afternoon.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from .engine import pipeline, preview as preview_engine
from .engine.fetcher import fetch, normalise_url
from .models import Audit, Lead, Preview

logger = logging.getLogger(__name__)

# Don't re-audit the same URL within this window. Most repeat scans are the same
# person hitting the button twice.
FRESH_FOR = timedelta(hours=12)

RATE_LIMIT_PER_HOUR = getattr(settings, "SCAN_RATE_LIMIT_PER_HOUR", 12)


def client_ip(request) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "")


def rate_limit_ok(ip: str) -> bool:
    """Simple fixed-window counter. Uses the cache, so it survives a restart
    badly - which is fine, this is a speed bump, not a security control."""
    if not ip:
        return True
    key = f"scanrate:{hashlib.sha256(ip.encode()).hexdigest()[:16]}"
    count = cache.get(key, 0)
    if count >= RATE_LIMIT_PER_HOUR:
        return False
    cache.set(key, count + 1, timeout=3600)
    return True


def recent_audit(url: str):
    """Return a recent audit for this URL, if we already have one."""
    try:
        normalised = normalise_url(url)
    except Exception:
        return None
    cutoff = timezone.now() - FRESH_FOR
    return (Audit.objects
            .filter(requested_url=normalised, ok=True, created_at__gte=cutoff)
            .order_by("-created_at")
            .first())


def get_or_create_lead(report, *, source=Lead.Source.SELF_SCAN) -> Lead:
    guess = report.business_guess or {}
    lead, created = Lead.objects.get_or_create(
        website=report.url,
        defaults={
            "business_name": guess.get("business_name") or report.page_title[:255],
            "industry": guess.get("industry") or "",
            "city": guess.get("city") or "",
            "country": guess.get("country") or "",
            "source": source,
        },
    )
    if report.scorecard:
        lead.latest_score = report.scorecard.overall
        lead.opportunity = report.scorecard.opportunity
        if lead.status == Lead.Status.DISCOVERED:
            lead.status = Lead.Status.AUDITED
        lead.save(update_fields=["latest_score", "opportunity", "status", "updated_at"])
    return lead


def capture_contact(audit, email: str):
    """A self-scan email is the highest quality contact you can get - the owner
    typed it themselves, on their own site, having just been shown a problem.
    Store it as CONFIRMED, not a guess."""
    if not (email and audit.lead):
        return None

    from .models import Contact, Lead

    contact, created = Contact.objects.get_or_create(
        lead=audit.lead,
        email=email,
        defaults={
            "confidence": Contact.Confidence.CONFIRMED,
            "source_note": "Scanned their own site and gave this address",
        },
    )
    # They came to you. That's warmer than anything you'd find by crawling.
    if audit.lead.source != Lead.Source.SELF_SCAN:
        audit.lead.source = Lead.Source.SELF_SCAN
        audit.lead.save(update_fields=["source", "updated_at"])
    return contact


def run_and_store(url: str, *, depth=pipeline.QUICK, requester_ip=None,
                  captured_email="", attach_lead=True,
                  source=Lead.Source.SELF_SCAN, business_name="") -> Audit:
    """Run the pipeline and persist the result. Returns an unsaved-then-saved Audit."""
    report = pipeline.run(
        url,
        depth=depth,
        business_name=business_name,
        psi_key=getattr(settings, "PAGESPEED_API_KEY", ""),
        sender=getattr(settings, "OUTREACH_SENDER_NAME", ""),
    )

    lead = None
    if report.ok and attach_lead:
        try:
            lead = get_or_create_lead(report, source=source)
        except Exception:
            logger.exception("Could not attach lead - saving audit without one.")

    audit = Audit.from_report(
        report, lead=lead, requester_ip=requester_ip, captured_email=captured_email
    )
    audit.save()
    return audit


def build_preview(lead: Lead, *, audit=None) -> Preview:
    """Fetch the site once more and generate a rebuilt hero from its own assets.

    Deliberately separate from the audit pipeline. Auditing is cheap and runs on
    everyone; this costs an LLM call and a page fetch, so it only runs on leads
    worth the spend - after a reply, or on a hot lead you've chosen by hand.
    """
    from django.conf import settings

    result = fetch(lead.website)
    data = preview_engine.build(
        result,
        known_name=lead.business_name,
        contact_whatsapp=getattr(settings, "CONTACT_WHATSAPP", ""),
        contact_email=getattr(settings, "CONTACT_EMAIL", ""),
    )
    brand, copy = data["brand"], data["copy"]

    obj = Preview.objects.create(
        lead=lead,
        audit=audit or lead.latest_audit,
        slug=Preview.make_slug(brand.name or data["domain"]),
        business_name=brand.name or lead.business_name,
        headline=copy["headline"],
        subheadline=copy["subheadline"],
        cta_label=copy["cta"],
        services=copy["services"],
        hero_image=brand.hero_image,
        logo=brand.logo,
        before_image=data["before_url"],
        phone=brand.phone,
        whatsapp=brand.whatsapp,
        email=brand.email,
        city=brand.city,
        industry=brand.industry,
        palette=data["palette"],
    )

    if lead.status in (Lead.Status.DISCOVERED, Lead.Status.AUDITED):
        lead.status = Lead.Status.PREVIEW_READY
        lead.save(update_fields=["status", "updated_at"])

    return obj
