"""
First messages to a lead, written as drafts that a person sends by hand.

Nothing here sends anything. Each draft becomes a WhatsApp or email button in
the admin and in JamiiTek Manage; pressing it opens WhatsApp or the mail app
with the text filled in, and the person reads it and sends it themselves.
That keeps every message a one-to-one note that someone chose to send, never
a bulk blast, and it costs nothing.

Messages are in Kiswahili, short, and always end with a way to opt out.
"""

from __future__ import annotations

import logging
from urllib.parse import quote, urlparse

from django.conf import settings

from .engine import ai_notes
from .engine.discovery import GROUP_LABELS_SW, tz_mobile
from .models import Lead, Outreach

logger = logging.getLogger(__name__)

OPT_OUT_SW = "Kama hupendi kupokea ujumbe kutoka kwetu tena, jibu ACHA na hatutakutumia tena."

OUTREACH_SW_SYSTEM = """Unaandika ujumbe wa kwanza wa WhatsApp kutoka kampuni ndogo ya
kutengeneza tovuti ya Kitanzania (JamiiTek) kwenda kwa mmiliki wa biashara ambaye
tovuti yake ina matatizo.

Sheria:
- Andika kwa Kiswahili sanifu, rahisi, cha heshima. Kama mtu mmoja anamwandikia mwingine.
- Anza na salamu fupi, kisha taja tatizo moja linalomgharimu wateja zaidi, kwa maneno rahisi.
  Usitumie maneno ya kitaalamu kama viewport, SEO, meta tag, schema.
- Taja alama ya tovuti (kati ya 100) mara moja tu.
- Usimtukane yeye wala aliyejenga tovuti. Usibuni tatizo ambalo halipo kwenye orodha.
- Usitaje bei. Usiahidi matokeo.
- Malizia kwa ombi moja dogo: "Ningependa kukutumia ripoti kamili bure. Nikutumie?"
- Chini ya maneno 70. Bila emoji. Bila sahihi - itaongezwa baadaye.
"""


def _sender() -> str:
    return getattr(settings, "OUTREACH_SENDER_NAME", "") or "JamiiTek"


def _signature_whatsapp() -> str:
    return f"{_sender()}\nwww.jamiitek.com"


def _signature_email() -> str:
    phone = getattr(settings, "CONTACT_WHATSAPP", "255750910158")
    pretty = "0" + phone[3:] if phone.startswith("255") else phone
    pretty = f"{pretty[:4]} {pretty[4:7]} {pretty[7:]}" if len(pretty) == 10 else pretty
    email = getattr(settings, "CONTACT_EMAIL", "info@jamiitek.com")
    return (f"Kila la heri,\n{_sender()}\nJamiiTek Digital Agency, Dar es Salaam\n"
            f"WhatsApp: {pretty}\nEmail: {email}\nwww.jamiitek.com")


def _domain(url: str) -> str:
    host = urlparse(url).hostname or url
    return host[4:] if host.startswith("www.") else host


def _kind(lead: Lead) -> str:
    return GROUP_LABELS_SW.get(lead.industry, "biashara")


def _no_website_text(lead: Lead) -> str:
    place = f" hapa {lead.city}" if lead.city else ""
    return (
        f"Habari za kazi. Tumeiona {lead.business_name} kwenye ramani ya mtandaoni{place}, "
        f"lakini hatukupata tovuti yenu. Wateja wengi siku hizi hutafuta {_kind(lead)} "
        "kwenye Google kabla ya kupiga simu, na bila tovuti wanaishia kwa washindani.\n\n"
        "Tunaweza kuwatengenezea tovuti rahisi yenye huduma zenu, namba ya WhatsApp na ramani "
        "ya kufika kwenu. Ningependa kukuonyesha mfano bure, bila gharama yoyote. Nikutumie?"
    )


def _weak_site_fallback(lead: Lead, audit) -> str:
    issue = ""
    findings = sorted((f for f in (audit.findings or []) if f.get("penalty", 0) > 0),
                      key=lambda f: -f.get("penalty", 0))
    if findings:
        issue = f" Tatizo kubwa tulilokuta: \"{findings[0].get('title', '')}\"."
    count = len(findings)
    return (
        f"Habari za kazi. Tumefanya ukaguzi wa bure wa tovuti ya {lead.business_name or _domain(lead.website)} "
        f"({_domain(lead.website)}) na imepata alama {audit.overall} kati ya 100.{issue} "
        f"Kwa jumla tumeona mambo {count} yanayoweza kuwakosesha wateja.\n\n"
        "Ningependa kukutumia ripoti kamili bure. Nikutumie?"
    )


def _weak_site_text(lead: Lead, audit) -> str:
    lines = [f"Biashara: {lead.business_name or _domain(lead.website)}",
             f"Tovuti: {_domain(lead.website)}",
             f"Alama: {audit.overall}/100", "Matatizo yaliyothibitishwa:"]
    for f in (audit.findings or []):
        if f.get("penalty", 0) > 0:
            lines.append(f"- [{f.get('severity', '')}] {f.get('title', '')}. {f.get('detail', '')}")
    out = ai_notes._call(
        [{"role": "system", "content": OUTREACH_SW_SYSTEM},
         {"role": "user", "content": "\n".join(lines[:16]) + "\n\nAndika ujumbe."}],
        temperature=0.5, max_tokens=260,
    )
    return out or _weak_site_fallback(lead, audit)


def _dead_site_text(lead: Lead) -> str:
    return (
        f"Habari za kazi. Tumejaribu kufungua tovuti ya {lead.business_name} "
        f"({_domain(lead.website)}) lakini haikufunguka. Mteja anayeitafuta "
        "biashara yenu mtandaoni anaishia kwenye ukurasa wa hitilafu na kuondoka.\n\n"
        "Tunaweza kuangalia tatizo na kuwashauri bure jinsi ya kuirudisha hewani. Nikutumie maelezo?"
    )


def draft_body(lead: Lead) -> str:
    """The message itself, without signature or opt-out line."""
    if not lead.website:
        return _no_website_text(lead)
    audit = lead.latest_audit
    if audit and audit.ok and audit.overall is not None:
        return _weak_site_text(lead, audit)
    if audit and not audit.ok:
        return _dead_site_text(lead)
    return ""


def subject_for(lead: Lead) -> str:
    if lead.website:
        return f"Ripoti ya bure ya tovuti ya {lead.business_name or _domain(lead.website)}"
    return f"Tovuti kwa ajili ya {lead.business_name}"


def make_drafts(lead: Lead) -> list:
    """Create WhatsApp and/or email drafts for a lead. Returns the new rows.

    Does nothing for an opted-out lead, a lead with no way to reach it, or a
    lead that already has a draft or a sent message.
    """
    if lead.opted_out or lead.outreach.exists():
        return []
    wa_number = tz_mobile(lead.whatsapp) or tz_mobile(lead.phone)
    if not wa_number:
        contact = lead.contacts.exclude(whatsapp="").first() or lead.contacts.exclude(phone="").first()
        if contact:
            wa_number = tz_mobile(contact.whatsapp) or tz_mobile(contact.phone)
    email = lead.email or (lead.contacts.exclude(email="").values_list("email", flat=True).first() or "")
    if not (wa_number or email):
        return []

    body = draft_body(lead)
    if not body:
        return []

    created = []
    if wa_number:
        created.append(Outreach.objects.create(
            lead=lead, channel=Outreach.Channel.WHATSAPP, to_address=wa_number,
            body=f"{body}\n\n{_signature_whatsapp()}\n\n{OPT_OUT_SW}",
        ))
    if email:
        created.append(Outreach.objects.create(
            lead=lead, channel=Outreach.Channel.EMAIL, to_address=email,
            subject=subject_for(lead),
            body=f"Habari,\n\n{body}\n\n{_signature_email()}\n\n{OPT_OUT_SW}",
        ))
    if lead.status in (Lead.Status.DISCOVERED, Lead.Status.AUDITED, Lead.Status.PREVIEW_READY):
        lead.status = Lead.Status.DRAFTED
        lead.save(update_fields=["status", "updated_at"])
    return created


def send_link(outreach: Outreach) -> str:
    """wa.me or mailto link that opens the draft ready to send by hand."""
    if outreach.channel == Outreach.Channel.WHATSAPP and outreach.to_address:
        return f"https://wa.me/{outreach.to_address}?text={quote(outreach.body)}"
    if outreach.channel == Outreach.Channel.EMAIL and outreach.to_address:
        return (f"mailto:{outreach.to_address}?subject={quote(outreach.subject)}"
                f"&body={quote(outreach.body)}")
    return ""
