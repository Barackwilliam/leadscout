"""What a person can do with a lead on the pipeline board.

Used by the Django admin board and by the API that JamiiTek Manage calls, so
both behave the same. Every action is one person's decision about one lead.
"""

from django.db import transaction
from django.utils import timezone

from . import outreach as drafts
from .models import Lead, Outreach

ACTIONS = {
    "sent": "Nimetuma",
    "replied": "Amejibu",
    "negotiating": "Tunazungumza",
    "won": "Tumepata kazi",
    "lost": "Hakuna kazi",
    "skip": "Si mteja wetu",
    "opt_out": "Ameomba tusimtumie tena",
    "redraft": "Andika upya",
    "site_template": "Tovuti ya mfano: template",
    "site_ai": "Tovuti ya mfano: AI",
    "not_whatsapp": "Si WhatsApp (tuma SMS)",
}


class ActionError(Exception):
    pass


@transaction.atomic
def apply(lead: Lead, action: str, *, outreach_id=None) -> Lead:
    if action not in ACTIONS:
        raise ActionError("unknown action")

    if action == "sent":
        msg = lead.outreach.filter(pk=outreach_id).first() if outreach_id else None
        if msg is None:
            raise ActionError("choose which message was sent")
        if msg.status == Outreach.Status.DRAFT:
            msg.mark_sent()
        lead.refresh_from_db()
        return lead

    if action == "redraft":
        if lead.opted_out:
            raise ActionError("this business asked not to be contacted")
        lead.outreach.filter(status=Outreach.Status.DRAFT).delete()
        if not lead.outreach.exists():
            if lead.status == Lead.Status.DRAFTED:
                lead.status = Lead.Status.AUDITED
                lead.save(update_fields=["status", "updated_at"])
            drafts.make_drafts(lead)
        lead.refresh_from_db()
        return lead

    if action == "not_whatsapp":
        drafts.switch_to_sms(lead)
        lead.refresh_from_db()
        return lead

    if action in ("site_template", "site_ai"):
        if lead.opted_out:
            raise ActionError("this business asked not to be contacted")
        if action == "site_ai":
            # Groq can take longer than a web request may last: do it in the
            # background. The report shows the new site a minute later.
            from . import sites
            if not sites._ai_ready():
                raise ActionError("AI haijawekwa (GROQ_API_KEY)")
            lead_id = lead.pk
            transaction.on_commit(lambda: _in_background(remake_site, lead_id, "ai"))
            return lead
        remake_site(lead.pk, "template")
        lead.refresh_from_db()
        return lead

    if action == "replied":
        lead.outreach.filter(status=Outreach.Status.SENT).update(
            status=Outreach.Status.REPLIED, replied_at=timezone.now())
        lead.status = Lead.Status.REPLIED
    elif action == "negotiating":
        lead.status = Lead.Status.NEGOTIATING
    elif action == "won":
        lead.status = Lead.Status.WON
    elif action == "lost":
        lead.status = Lead.Status.LOST
    elif action == "skip":
        lead.outreach.filter(status=Outreach.Status.DRAFT).delete()
        lead.status = Lead.Status.REJECTED
    elif action == "opt_out":
        lead.outreach.filter(status=Outreach.Status.DRAFT).delete()
        lead.opted_out = True
        lead.status = Lead.Status.OPTED_OUT
    lead.save()
    return lead


def _in_background(fn, *args):
    import threading
    from django.db import connection

    def run():
        try:
            fn(*args)
        finally:
            connection.close()
    threading.Thread(target=run, daemon=True).start()


def remake_site(lead_id, source: str):
    """Make the lead's sample site again (same link) and rebuild unsent drafts
    so they carry it. Raises ActionError when the wanted kind could not be made."""
    import logging
    from . import sites
    from .models import LeadSite
    lead = Lead.objects.get(pk=lead_id)
    try:
        site = sites.make_site(lead, source=source)
    except Exception:
        logging.getLogger(__name__).exception("Remaking site failed for %s", lead_id)
        site = None
    wanted = LeadSite.Source.AI if source == "ai" else LeadSite.Source.TEMPLATE
    if site is None or site.source != wanted:
        note = ("AI haikuweza kutengeneza tovuti ya mfano; jaribu tena baadaye" if source == "ai"
                else "Hakuna template hai inayofaa kundi la biashara hii")
        Lead.objects.filter(pk=lead_id).update(pipeline_note=note[:255])
        if source == "template":
            raise ActionError(note)
        return None
    redraft(lead)
    return site


def redraft(lead):
    """Rebuild a lead's unsent drafts so they carry its current sample site.
    A lead that already got a message keeps it as it is."""
    with transaction.atomic():
        if lead.outreach.filter(status=Outreach.Status.DRAFT).exists() and \
                not lead.outreach.exclude(status=Outreach.Status.DRAFT).exists():
            lead.outreach.filter(status=Outreach.Status.DRAFT).delete()
            if lead.status == Lead.Status.DRAFTED:
                lead.status = Lead.Status.AUDITED
                lead.save(update_fields=["status", "updated_at"])
            drafts.make_drafts(lead)
