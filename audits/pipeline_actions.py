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

    if action in ("site_template", "site_ai"):
        if lead.opted_out:
            raise ActionError("this business asked not to be contacted")
        from . import sites
        site = sites.make_site(lead, source="template" if action == "site_template" else "ai")
        if action == "site_ai" and site.source != site.Source.AI:
            raise ActionError("AI haikuweza kutengeneza ukurasa sasa hivi; jaribu tena baadaye")
        if action == "site_template" and site.source != site.Source.TEMPLATE:
            raise ActionError("hakuna template hai inayofaa kundi la biashara hii")
        # Drafts not sent yet pick up the link.
        if lead.outreach.filter(status=Outreach.Status.DRAFT).exists() and \
                not lead.outreach.exclude(status=Outreach.Status.DRAFT).exists():
            lead.outreach.filter(status=Outreach.Status.DRAFT).delete()
            if lead.status == Lead.Status.DRAFTED:
                lead.status = Lead.Status.AUDITED
                lead.save(update_fields=["status", "updated_at"])
            drafts.make_drafts(lead)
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
