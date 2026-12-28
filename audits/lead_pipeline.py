"""
The background lead pipeline: find -> check -> draft -> (person sends).

Render's free plan has no background worker and no cron, so the pipeline runs
in small steps inside the web service itself. Any request can start a step -
the uptime monitor's ping every five minutes is enough - and a database lock
makes sure only one step runs at a time, even with several processes.

One step does a little of each stage, so a sleeping service that wakes for a
single ping still moves every lead forward:

  1. FIND    one small OpenStreetMap search (one kind of business, one part of
             one city), up to the daily limit. Businesses with no website at
             all go straight to "report ready".
  2. CHECK   audit a few sites. Healthy sites are set aside - not a lead.
  3. DRAFT   write WhatsApp / email drafts for the best leads that have a way
             to reach them. Nothing is sent; a person presses the button.
  4. POSTER  ask JamiiTek Studio for one sample poster for a hot lead.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import timedelta

from django.conf import settings
from django.db import close_old_connections, connection
from django.db.models import Q
from django.utils import timezone

from . import outreach
from .engine import discovery, pipeline as engine
from .engine.fetcher import FetchError, fetch
from .engine.preview import extract_brand
from .email_site import site_from_email
from .models import Audit, Lead, PipelineState

logger = logging.getLogger(__name__)

LOCK_FOR = timedelta(minutes=10)
# Below this the site is fine and the business is not worth a cold message.
MIN_OPPORTUNITY = 45
POSTER_MIN_OPPORTUNITY = 70
NO_CONTACT_NOTE = "Hakuna njia ya kuwasiliana"


# ---------------------------------------------------------------------------
# Locking

def claim(*, force=False) -> bool:
    """Take the step lock if it's free and a step is due. True if we got it."""
    now = timezone.now()
    state = PipelineState.load()
    if not state.enabled and not force:
        return False
    due_before = now - timedelta(minutes=max(1, state.step_every_minutes))
    qs = PipelineState.objects.filter(pk=state.pk).filter(
        Q(locked_until__isnull=True) | Q(locked_until__lt=now))
    if not force:
        qs = qs.filter(Q(last_step_at__isnull=True) | Q(last_step_at__lte=due_before))
    return qs.update(locked_until=now + LOCK_FOR) == 1


def release(summary: str, error: str = ""):
    PipelineState.objects.filter(pk=1).update(
        locked_until=None, last_step_at=timezone.now(),
        last_step_summary=summary[:255], last_error=error[:2000])


# ---------------------------------------------------------------------------
# Stages

def _reset_day(state: PipelineState):
    today = timezone.localdate()
    if state.day != today:
        state.day = today
        state.discovered_today = 0
        state.save(update_fields=["day", "discovered_today"])


def _no_site_opportunity(place) -> int:
    if discovery.tz_mobile(place.whatsapp) or discovery.tz_mobile(place.phone):
        return 80
    if place.email:
        return 65
    return 40


BACKOFF = timedelta(minutes=30)
NO_SITE_NOTE = "Haina tovuti"
BLOCKED_NOTE = "Tovuti ilizuia ukaguzi wetu (cookies au roboti)"
DUPLICATE_NOTE = "Nakala ya lead nyingine"
SKIPPED_NOTE = "Tovuti ya JamiiTek au mteja wetu"


def name_key(name: str) -> str:
    """Business name reduced to letters and digits, for spotting the same
    place mapped twice (a building and a point inside it, for example)."""
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def find_duplicate(name: str, city: str, exclude_pk=None):
    key = name_key(name)
    if not key:
        return None
    qs = Lead.objects.filter(city__iexact=city,
                             source__in=[Lead.Source.OSM, Lead.Source.OVERTURE])
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    for lead in qs.only("id", "business_name").iterator():
        if name_key(lead.business_name) == key:
            return lead
    return None


def find(state: PipelineState) -> int:
    """One OpenStreetMap search. Returns how many new leads were stored."""
    room = state.discover_per_day - state.discovered_today
    if room <= 0:
        return 0
    now = timezone.now()
    if state.next_search_at and state.next_search_at > now:
        return 0            # fair use: space searches out, and back off when refused
    waiting = Lead.objects.filter(status=Lead.Status.DISCOVERED).exclude(website="").count()
    if waiting >= 15:
        return 0            # let the checks catch up first

    steps = discovery.plan(state.city_list(), state.group_list())
    if not steps:
        return 0
    city, group, box = steps[state.cursor % len(steps)]

    try:
        places = discovery.search(city, group, box)
    except discovery.DiscoveryError as exc:
        # Refused or busy: wait before asking again, and retry the same tile.
        state.next_search_at = now + BACKOFF
        state.save(update_fields=["next_search_at"])
        raise exc

    state.cursor = (state.cursor + 1) % len(steps)
    state.next_search_at = now + timedelta(minutes=max(1, state.search_every_minutes))
    state.save(update_fields=["cursor", "next_search_at"])

    added = 0
    for place in places:
        if added >= room:
            break
        if not place.contactable:
            continue
        site = place.website or site_from_email(place.email)
        if site and state.is_skipped(site):
            continue
        if Lead.objects.filter(osm_ref=place.osm_ref).exists():
            continue
        if site and Lead.objects.filter(website=site).exists():
            continue
        twin = find_duplicate(place.name, place.city)
        if twin is not None:
            _merge_contacts(twin, place)
            continue
        lead = Lead(
            business_name=place.name, website=site, industry=place.group,
            website_from_email=bool(site) and not place.website,
            category=place.category, city=place.city, country="Tanzania",
            osm_ref=place.osm_ref, phone=place.phone,
            whatsapp=discovery.tz_mobile(place.whatsapp), email=place.email,
            address=place.address, latitude=place.lat, longitude=place.lon,
            source=Lead.Source.OSM,
        )
        if not site:
            lead.status = Lead.Status.AUDITED
            lead.opportunity = _no_site_opportunity(place)
            lead.pipeline_note = "Haina tovuti"
        lead.save()
        added += 1

    if added:
        state.discovered_today += added
        state.save(update_fields=["discovered_today"])
    return added


def _merge_contacts(lead: Lead, place):
    """Fill contact details the first listing lacked from a second listing of
    the same business. Never overwrites."""
    changed = []
    if not lead.phone and place.phone:
        lead.phone, changed = place.phone, changed + ["phone"]
    wa = discovery.tz_mobile(place.whatsapp)
    if not lead.whatsapp and wa:
        lead.whatsapp, changed = wa, changed + ["whatsapp"]
    if not lead.email and place.email:
        lead.email, changed = place.email, changed + ["email"]
    if not lead.website and place.website:
        lead.website, changed = place.website, changed + ["website"]
    if changed:
        lead.save(update_fields=changed + ["updated_at"])


def _fill_contacts_from_site(lead: Lead):
    """If the listing had no phone or email, read them off the site itself."""
    if lead.phone or lead.whatsapp or lead.email:
        return
    try:
        brand = extract_brand(fetch(lead.website), known_name=lead.business_name)
    except FetchError:
        return
    except Exception:
        logger.exception("Contact read failed for %s", lead.website)
        return
    lead.phone = (brand.phone or "")[:40]
    lead.whatsapp = discovery.tz_mobile(brand.whatsapp)
    lead.email = (brand.email or "")[:254] if "@" in (brand.email or "") else ""


def check(state: PipelineState) -> int:
    """Audit a few waiting sites. Returns how many were checked."""
    leads = list(Lead.objects.filter(status=Lead.Status.DISCOVERED, audits__isnull=True)
                 .exclude(website="").order_by("created_at")[:state.audits_per_step])
    for lead in leads:
        if state.is_skipped(lead.website):
            lead.status = Lead.Status.REJECTED
            lead.pipeline_note = SKIPPED_NOTE
            lead.save(update_fields=["status", "pipeline_note", "updated_at"])
            continue
        report = engine.run(
            lead.website, depth=engine.STANDARD, business_name=lead.business_name,
            psi_key=getattr(settings, "PAGESPEED_API_KEY", ""),
        )
        audit = Audit.from_report(report, lead=lead)
        audit.save()
        lead.photos = list(report.photos or [])
        if report.ok and report.scorecard:
            lead.latest_score = report.scorecard.overall
            lead.opportunity = report.scorecard.opportunity
            if lead.opportunity < MIN_OPPORTUNITY:
                lead.status = Lead.Status.REJECTED
                lead.pipeline_note = "Tovuti iko vizuri"
            else:
                lead.status = Lead.Status.AUDITED
                lead.pipeline_note = ""
                _fill_contacts_from_site(lead)
        elif report.blocked:
            # A cookie wall or robot check: we never saw the site, so we have
            # nothing true to tell the owner about it.
            lead.status = Lead.Status.REJECTED
            lead.pipeline_note = BLOCKED_NOTE
        elif lead.website_from_email:
            # Only a guess from their email domain, and nothing opens there:
            # treat it as a business with no website, as the listing said.
            lead.website = ""
            lead.status = Lead.Status.AUDITED
            lead.opportunity = _no_site_opportunity(lead)
            lead.pipeline_note = NO_SITE_NOTE
        else:
            # A site that doesn't open at all is costing them every visitor.
            lead.status = Lead.Status.AUDITED
            lead.opportunity = 75
            lead.pipeline_note = f"Tovuti haifunguki ({(report.error or '')[:80]})"
        lead.save()
    return len(leads)


PHOTOS_PER_STEP = 2
PHOTO_STATUSES = [Lead.Status.AUDITED, Lead.Status.PREVIEW_READY, Lead.Status.DRAFTED,
                  Lead.Status.CONTACTED, Lead.Status.REPLIED]


def fill_photos(state: PipelineState) -> int:
    """Look for photos on the sites of leads checked before photos were kept.

    William, Dec 28 2026: use the business's own photos in its sample site.
    A couple a step, so the free plan isn't kept busy.
    """
    from .engine import photos as photo_finder
    from .engine.fetcher import FetchError, fetch
    from bs4 import BeautifulSoup

    leads = list(Lead.objects.filter(photos__isnull=True, status__in=PHOTO_STATUSES)
                 .exclude(website="").order_by("-opportunity", "created_at")[:PHOTOS_PER_STEP])
    for lead in leads:
        try:
            fr = fetch(lead.website)
            found = photo_finder.find_photos(BeautifulSoup(fr.html, "html.parser"), fr.url)
        except FetchError:
            found = []
        except Exception:
            logger.exception("Photo search failed for lead %s", lead.pk)
            found = []
        lead.photos = found
        lead.save(update_fields=["photos", "updated_at"])
    return len(leads)


def draft(state: PipelineState) -> int:
    """Write drafts for the best leads ready for one. Returns drafts made."""
    leads = (Lead.objects
             .filter(status__in=[Lead.Status.AUDITED, Lead.Status.PREVIEW_READY],
                     opted_out=False, opportunity__gte=MIN_OPPORTUNITY, outreach__isnull=True)
             .exclude(pipeline_note=NO_CONTACT_NOTE)
             .order_by("-opportunity", "created_at")[:state.drafts_per_step])
    made = 0
    ai_left = 1     # Groq's free tier takes about one full page a minute
    for lead in leads:
        if _wants_ai_site(lead, state):
            if ai_left == 0:
                continue        # its turn comes next step, so it still gets an AI page
            ai_left -= 1
        if lead.website and state.is_skipped(lead.website):
            lead.status = Lead.Status.REJECTED
            lead.pipeline_note = SKIPPED_NOTE
            lead.save(update_fields=["status", "pipeline_note", "updated_at"])
            continue
        _site_first(lead, state)
        _poster_first(lead)
        new = outreach.make_drafts(lead)
        if new:
            made += len(new)
        else:
            lead.pipeline_note = NO_CONTACT_NOTE
            lead.save(update_fields=["pipeline_note", "updated_at"])
    return made


def _wants_ai_site(lead: Lead, state: PipelineState) -> bool:
    from . import sites
    from .models import LeadSite
    if LeadSite.objects.filter(lead=lead).exists():
        return False
    return sites.needs_ai(lead, state.site_source)


def _site_first(lead: Lead, state: PipelineState):
    """Every lead with a way to reach it gets a sample website before its
    draft, so the message can link to it. A failure never blocks the draft."""
    from . import sites
    from .models import LeadSite
    if state.site_source == "off" or LeadSite.objects.filter(lead=lead).exists():
        return
    if not (lead.phone or lead.whatsapp or lead.email or lead.contacts.exists()):
        return
    try:
        sites.make_site(lead, source=state.site_source)
    except Exception:
        logger.exception("Sample site before draft failed for %s", lead.pk)


def _poster_first(lead: Lead):
    """Hot leads get their sample poster before the draft, so the message can
    link to it. A failed poster never blocks the draft."""
    from . import studio
    from .models import PitchPoster
    if not studio.configured() or (lead.opportunity or 0) < POSTER_MIN_OPPORTUNITY:
        return
    if PitchPoster.objects.filter(lead=lead).exists():
        return
    try:
        studio.make_poster(lead)
    except Exception:
        logger.exception("Poster before draft failed for %s", lead.pk)


def poster(state: PipelineState) -> int:
    from . import studio
    if not studio.configured():
        return 0
    lead = (Lead.objects
            .filter(status=Lead.Status.DRAFTED, opportunity__gte=POSTER_MIN_OPPORTUNITY,
                    poster__isnull=True, opted_out=False)
            .order_by("-opportunity").first())
    if not lead:
        return 0
    return 1 if studio.make_poster(lead) else 0


# ---------------------------------------------------------------------------

def run_step(*, force=False) -> str:
    """Run one step if it's due. Returns a short summary ('' if skipped)."""
    if not claim(force=force):
        return ""
    summary, error = "", ""
    counts = {"found": 0, "overture": 0, "checked": 0, "photos": 0, "drafts": 0, "posters": 0}
    try:
        state = PipelineState.load()
        _reset_day(state)
        from . import overture_feed
        for name, stage in (("overture", overture_feed.promote), ("found", find),
                            ("checked", check), ("photos", fill_photos),
                            ("drafts", draft), ("posters", poster)):
            try:
                counts[name] = stage(state)
            except discovery.DiscoveryError as exc:
                error += f"{name}: map search failed ({exc}). "
            except Exception as exc:
                logger.exception("Pipeline stage %s failed", name)
                error += f"{name}: {exc.__class__.__name__}: {str(exc)[:200]}. "
        summary = (f"overture {counts['overture']}, found {counts['found']}, "
                   f"checked {counts['checked']}, photos {counts['photos']}, "
                   f"drafts {counts['drafts']}, posters {counts['posters']}")
        return summary
    finally:
        release(summary or "failed", error)


# ---------------------------------------------------------------------------
# Starting steps from ordinary requests

_next_look = 0.0
_look_lock = threading.Lock()


def _background_step():
    try:
        close_old_connections()
        run_step()
    except Exception:
        logger.exception("Background pipeline step crashed")
    finally:
        connection.close()


def kick():
    """Start a step in a background thread, at most one look per minute per
    process. Cheap enough to call on every request."""
    global _next_look
    if not getattr(settings, "PIPELINE_AUTORUN", False):
        return
    now = time.monotonic()
    with _look_lock:
        if now < _next_look:
            return
        _next_look = now + 60
    threading.Thread(target=_background_step, name="lead-pipeline", daemon=True).start()


def start_now():
    """Run a step right away in the background, ignoring the timer (Manage's
    'run now' button). Still respects the lock."""
    def go():
        try:
            close_old_connections()
            run_step(force=True)
        finally:
            connection.close()
    threading.Thread(target=go, name="lead-pipeline-now", daemon=True).start()


class PipelineKickMiddleware:
    """Lets any request wake the pipeline. Runs after the response is built so
    the visitor never waits for it."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        try:
            kick()
        except Exception:
            logger.exception("Could not start pipeline step")
        return response
