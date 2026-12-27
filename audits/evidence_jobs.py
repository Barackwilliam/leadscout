"""
Making photo evidence in the background.

Google PageSpeed takes 20-40 s, far longer than a visitor should wait for the
score, and longer than gunicorn lets one request run on Render's free plan. So
the public scan answers at once, and this module starts a small thread in the
same process that asks Google for the phone screenshot. The page polls
/scan/evidence/<id>/ until the picture is ready.

No queue, no worker service, no extra cost. If Render restarts while a photo
is being made, the row stays "pending"; after STALE_AFTER the next scan of the
same site simply tries again.
"""

from __future__ import annotations

import logging
import threading
from datetime import timedelta

from django.conf import settings
from django.db import close_old_connections, connection, transaction
from django.utils import timezone

from .engine import evidence as engine
from .models import Audit, Evidence

logger = logging.getLogger(__name__)

# Never more than this many Google calls at once from one Render instance.
_SLOTS = threading.BoundedSemaphore(getattr(settings, "SCAN_EVIDENCE_PARALLEL", 2))

STALE_AFTER = timedelta(minutes=4)
RETRY_FAILED_AFTER = timedelta(hours=1)


def enabled() -> bool:
    return getattr(settings, "SCAN_EVIDENCE_ENABLED", True)


def start(audit: Audit, *, background=None) -> Evidence | None:
    """Make sure this audit has evidence or is getting it. Cheap to call twice."""
    if not (enabled() and audit.ok and audit.final_url):
        return None
    if background is None:
        background = getattr(settings, "SCAN_EVIDENCE_BACKGROUND", True)

    ev, created = Evidence.objects.get_or_create(audit=audit)
    if not created:
        now = timezone.now()
        stale = ev.status == Evidence.Status.PENDING and ev.created_at < now - STALE_AFTER
        retry = (ev.status == Evidence.Status.FAILED
                 and (ev.finished_at or ev.created_at) < now - RETRY_FAILED_AFTER)
        if not (stale or retry):
            return ev
        ev.status, ev.error, ev.finished_at = Evidence.Status.PENDING, "", None
        Evidence.objects.filter(pk=ev.pk).update(
            status=ev.status, error="", finished_at=None, created_at=now)

    if background:
        pk = ev.pk
        transaction.on_commit(lambda: threading.Thread(
            target=_run_in_thread, args=(pk,), daemon=True,
            name=f"evidence-{audit.pk}").start())
    else:
        run(ev.pk)
    return ev


def _run_in_thread(evidence_id: int) -> None:
    with _SLOTS:
        try:
            run(evidence_id)
        finally:
            # A thread gets its own database connection; give it back.
            close_old_connections()
            connection.close()


def run(evidence_id: int) -> None:
    ev = Evidence.objects.select_related("audit").filter(pk=evidence_id).first()
    if ev is None:
        return
    audit = ev.audit
    try:
        result = engine.capture(audit.final_url,
                                api_key=getattr(settings, "PAGESPEED_API_KEY", ""))
    except Exception:   # capture() shouldn't raise, but never leave it pending
        logger.exception("Evidence capture crashed for audit %s", audit.pk)
        result = engine.Evidence(error="Something went wrong while taking the photo")

    ev.finished_at = timezone.now()
    if not result.ok:
        ev.status, ev.error = Evidence.Status.FAILED, result.error[:200]
        ev.save(update_fields=["status", "error", "finished_at"])
        return

    ev.status = Evidence.Status.READY
    ev.image, ev.mime = result.image, result.mime
    ev.width, ev.height = result.width, result.height
    ev.marks, ev.notes, ev.metrics = result.marks, result.notes, result.metrics
    ev.error = ""
    try:
        ev.save()
    except Exception as exc:
        # e.g. the database refusing a very large picture: record why rather
        # than leaving the photo "pending" for ever.
        logger.exception("Could not save evidence for audit %s", audit.pk)
        Evidence.objects.filter(pk=ev.pk).update(
            status=Evidence.Status.FAILED, finished_at=ev.finished_at,
            error=f"Could not save the photo: {exc.__class__.__name__}"[:200])
        return

    # Keep Google's own numbers next to the audit, for the admin side.
    if result.metrics and not audit.pagespeed:
        audit.pagespeed = {k: v for k, v in result.metrics.items() if v is not None}
        audit.save(update_fields=["pagespeed"])
