"""Feeds Overture Maps businesses into the lead board.

1. import_release(): about once a month, copy Tanzanian businesses from the
   newest Overture release into OvertureCandidate (runs in the background;
   reads a few MB, see engine/overture.py).
2. promote(): each pipeline step, move a few candidates onto the board as
   leads, best first (a mobile number and no website, then highest
   confidence), inside the same daily limit as the OpenStreetMap search.
"""

from __future__ import annotations

import logging
import threading
from datetime import timedelta

from django.db import connection, transaction
from django.utils import timezone

from .email_site import site_from_email
from .engine import discovery, overture
from .models import Lead, OvertureCandidate, PipelineState

logger = logging.getLogger(__name__)

REFRESH_EVERY = timedelta(days=30)
RUN_TIMEOUT = timedelta(hours=1)
BATCH = 500


def due(state: PipelineState, now=None) -> bool:
    now = now or timezone.now()
    if not state.overture_enabled:
        return False
    if state.overture_started_at and now - state.overture_started_at < RUN_TIMEOUT:
        return False            # an import is running (or crashed less than an hour ago)
    return not state.overture_imported_at or now - state.overture_imported_at >= REFRESH_EVERY


def claim_import() -> bool:
    now = timezone.now()
    with transaction.atomic():
        state = PipelineState.objects.select_for_update().get(pk=1)
        if not due(state, now):
            return False
        state.overture_started_at = now
        state.save(update_fields=["overture_started_at"])
    return True


def import_release(release: str = "") -> int:
    """Copy one release's Tanzanian businesses into OvertureCandidate. Returns
    how many new candidates were stored. Existing ones are left as they are,
    so a business already on the board is never added twice."""
    stored = 0
    note = ""
    try:
        release = release or overture.latest_release()
        known = set(OvertureCandidate.objects.values_list("overture_id", flat=True))
        batch = []
        for row in overture.tanzania_rows(release):
            place = overture.to_place(row)
            if place is None or place.overture_id in known:
                continue
            known.add(place.overture_id)
            batch.append(OvertureCandidate(
                overture_id=place.overture_id, name=place.name, group=place.group,
                category=place.category, phone=place.phone, website=place.website,
                email=place.email, city=place.city, address=place.address,
                latitude=place.lat, longitude=place.lon, confidence=place.confidence,
                has_mobile=bool(discovery.tz_mobile(place.phone)), release=release,
            ))
            if len(batch) >= BATCH:
                OvertureCandidate.objects.bulk_create(batch, ignore_conflicts=True)
                stored += len(batch)
                batch = []
        if batch:
            OvertureCandidate.objects.bulk_create(batch, ignore_conflicts=True)
            stored += len(batch)
        note = f"{release}: {stored} new"
        PipelineState.objects.filter(pk=1).update(
            overture_release=release, overture_imported_at=timezone.now(),
            overture_started_at=None, overture_note=note[:255])
    except Exception as exc:
        logger.exception("Overture import failed")
        note = f"import failed: {exc.__class__.__name__}: {str(exc)[:150]}"
        # Try again in an hour, not in a month.
        PipelineState.objects.filter(pk=1).update(overture_note=note[:255])
    return stored


def start_import_if_due():
    from django.conf import settings
    if not getattr(settings, "OVERTURE_AUTOIMPORT", False) or not claim_import():
        return False

    def run():
        try:
            import_release()
        finally:
            connection.close()
    threading.Thread(target=run, name="overture-import", daemon=True).start()
    return True


def _opportunity(c: OvertureCandidate) -> int:
    if c.has_mobile:
        return 80
    if c.email:
        return 65
    return 40


def promote(state: PipelineState) -> int:
    """Put a few candidates on the board. Returns leads added."""
    from .lead_pipeline import _merge_contacts, find_duplicate
    if not state.overture_enabled:
        return 0
    start_import_if_due()
    room = min(state.discover_per_day - state.discovered_today, state.overture_per_step)
    if room <= 0:
        return 0
    waiting = Lead.objects.filter(status=Lead.Status.DISCOVERED).exclude(website="").count()
    qs = OvertureCandidate.objects.filter(promoted=False)
    if waiting >= 15:
        qs = qs.filter(website="")      # sites to check can wait for the checker
    picks = list(qs.order_by("-has_mobile", "website", "-confidence", "id")[:room * 2])
    added = 0
    for c in picks:
        if added >= room:
            break
        site = c.website or site_from_email(c.email)
        if site and not c.website and waiting >= 15:
            continue            # its domain needs a check: wait for the checker
        OvertureCandidate.objects.filter(pk=c.pk).update(promoted=True)
        if site and state.is_skipped(site):
            continue
        if site and Lead.objects.filter(website=site).exists():
            continue
        twin = find_duplicate(c.name, c.city)
        if twin is not None:
            _merge_contacts(twin, _as_place(c))
            continue
        lead = Lead(
            business_name=c.name, website=site, industry=c.group, category=c.category,
            website_from_email=bool(site) and not c.website,
            city=c.city, country="Tanzania", phone=c.phone, email=c.email, address=c.address,
            latitude=c.latitude, longitude=c.longitude, source=Lead.Source.OVERTURE,
            whatsapp=discovery.tz_mobile(c.phone),
        )
        if not site:
            lead.status = Lead.Status.AUDITED
            lead.opportunity = _opportunity(c)
            lead.pipeline_note = "Haina tovuti"
        lead.save()
        added += 1
    if added:
        state.discovered_today += added
        state.save(update_fields=["discovered_today"])
    return added


def _as_place(c: OvertureCandidate):
    from types import SimpleNamespace
    return SimpleNamespace(phone=c.phone, whatsapp="", email=c.email, website=c.website)
