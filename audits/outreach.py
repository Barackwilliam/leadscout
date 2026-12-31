"""
First messages to a lead, written as drafts that a person sends by hand.

Nothing here sends anything. Each draft becomes a WhatsApp or email button in
the admin and in JamiiTek Manage; pressing it opens WhatsApp or the mail app
with the text filled in, and the person reads it and sends it themselves.
That keeps every message a one-to-one note that someone chose to send, never
a bulk blast, and it costs nothing.

Every message has the same clear shape (Dec 26 2026, William: "boresha namna
ujumbe unavyotengenezwa"):

  1. Greeting with their name.
  2. Who is writing, and the one thing we noticed (no website, a weak site or
     a site that doesn't open) in plain words, tied to what it costs them.
  3. The free sample poster made for them by JamiiTek Studio, when there is one.
  4. Three short lines on what they would get.
  5. One easy ask: reply YES.
  6. Signature, then the opt-out line (reply STOP).

Messages are in English (Dec 31 2026, William: "weka tu ujumbe uwe kingereza
na uwe wa namna hii", with his sample) and only state what we know. The
businesses come from OpenStreetMap and Overture, so the message says "online
maps", never "Google Maps".
"""

from __future__ import annotations

import logging
import re
from urllib.parse import quote, urlparse

from django.conf import settings

from .engine import ai_notes
from .engine.discovery import tz_mobile
from .models import Lead, Outreach

logger = logging.getLogger(__name__)

OPT_OUT = "If you'd prefer not to hear from us again, just reply STOP."


def _ask(channel: str) -> str:
    # WhatsApp bolds *one* star; an email shows stars as they are.
    word = "*YES*" if channel == "whatsapp" else "YES"
    return (f"If you're interested, simply reply {word} and I'll send you more information. "
            "There's no charge for the discussion.")


# What a customer would type into Google, per kind of business.
SEARCH_PHRASES = {
    "hotel": "hotels in {city}", "guest_house": "guest houses in {city}",
    "hostel": "hostels in {city}", "motel": "lodges in {city}",
    "apartment": "apartments in {city}",
    "restaurant": "restaurants in {city}", "cafe": "cafes in {city}",
    "fast_food": "fast food in {city}", "bar": "bars in {city}",
    "ice_cream": "ice cream in {city}",
    "clinic": "clinics in {city}", "dentist": "dentists in {city}",
    "pharmacy": "pharmacies in {city}", "doctors": "doctors in {city}",
    "hospital": "hospitals in {city}", "veterinary": "vets in {city}",
    "school": "schools in {city}", "college": "colleges in {city}",
    "kindergarten": "nursery schools in {city}", "driving_school": "driving schools in {city}",
    "language_school": "language courses in {city}",
}
GROUP_PHRASES = {
    "hotels": "places to stay in {city}", "food": "restaurants in {city}",
    "health": "clinics in {city}", "shops": "shops in {city}",
    "offices": "services in {city}", "schools": "schools in {city}",
    "trades": "repair services in {city}",
}

# Kiswahili names for the kinds of business, for posters and messages.
CATEGORY_SW = {
    "hotel": "Hoteli", "guest_house": "Nyumba ya wageni", "hostel": "Hosteli", "motel": "Lodge",
    "apartment": "Apartment", "restaurant": "Mgahawa", "cafe": "Cafe", "fast_food": "Chakula",
    "bar": "Baa", "ice_cream": "Ice cream", "clinic": "Kliniki", "dentist": "Daktari wa meno",
    "pharmacy": "Duka la dawa", "doctors": "Daktari", "hospital": "Hospitali",
    "veterinary": "Daktari wa mifugo", "school": "Shule", "college": "Chuo",
    "kindergarten": "Shule ya awali", "driving_school": "Shule ya udereva",
    "language_school": "Chuo cha lugha",
}
GROUP_SW = {
    "hotels": "Malazi", "food": "Mgahawa", "health": "Huduma ya afya", "shops": "Duka",
    "offices": "Ofisi", "schools": "Shule", "trades": "Fundi",
}

BENEFITS_NO_SITE = ("Photos and details of your products and services",
                    "WhatsApp and call buttons",
                    "A map showing customers how to find you")
BENEFITS_WEAK_SITE = ("Fast loading on phones", "Easy for customers to find on Google",
                      "A WhatsApp button for customers")

OPENING_SYSTEM = """You write one paragraph of a WhatsApp message from JamiiTek (a small web
agency in Dar es Salaam) to the owner of a business whose website has problems.

Write ONE paragraph only, 2 or 3 sentences, in plain, polite English:
- Start with "We ran a free check of your website" and give the score (out of 100) once.
- Then name the ONE problem that costs them the most customers, in everyday words, and what it
  means for a customer (e.g. "a customer opening it on a phone leaves before the page loads").
- No technical words (viewport, SEO, meta tag, schema, LCP).
- Don't invent a problem that isn't in the list. No prices. No greeting. No signature. No emoji.
"""


def sender_name() -> str:
    return getattr(settings, "OUTREACH_SENDER_NAME", "") or "William"


def pretty_phone(raw: str) -> str:
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    if digits.startswith("255") and len(digits) == 12:
        digits = "0" + digits[3:]
    if len(digits) == 10:
        return f"{digits[:4]} {digits[4:7]} {digits[7:]}"
    return raw


def _our_phone() -> str:
    return pretty_phone(getattr(settings, "CONTACT_WHATSAPP", "255750910158"))


def _domain(url: str) -> str:
    host = urlparse(url).hostname or url
    return host[4:] if host.startswith("www.") else host


# The name often says more than the map tag: "Liary's Bar And Guest House" is
# tagged as a bar but takes guests.
NAME_HINTS = (
    (re.compile(r"\b(guest ?house|lodge|inn|motel)\b", re.I), "guest_house"),
    (re.compile(r"\bhotel\b", re.I), "hotel"),
)


def _kind(lead: Lead) -> str:
    for pattern, kind in NAME_HINTS:
        if pattern.search(lead.business_name or ""):
            return kind
    return lead.category


def category_label(lead: Lead) -> str:
    return CATEGORY_SW.get(_kind(lead)) or GROUP_SW.get(lead.industry, "")


def search_phrase(lead: Lead) -> str:
    city = lead.city or "Tanzania"
    pattern = (SEARCH_PHRASES.get(_kind(lead)) or GROUP_PHRASES.get(lead.industry)
               or "huduma {city}")
    return pattern.format(city=city)


def _poster_line(poster_url: str, *, has_site: bool) -> str:
    if not poster_url:
        return ""
    what = "your new website could look" if has_site else "your business could look online"
    return f"We've prepared a free example of how {what}. You can view it here:\n\n{poster_url}"


def _bullets(items) -> str:
    return "\n\n".join(f"• {x}" for x in items)


# --- the one thing we noticed ----------------------------------------------

def _no_site_opening(lead: Lead) -> str:
    place = f" in {lead.city}" if lead.city else ""
    return (
        f"My name is {sender_name()} from JamiiTek, based in Dar es Salaam. We came across your "
        f"business on online maps{place}, but couldn't find your website. This means that when "
        f"someone searches for \"{search_phrase(lead)}\" on Google today, they may not find your "
        "business and could end up choosing your competitors instead."
    )


def _weak_site_fallback(lead: Lead, audit) -> str:
    findings = [f for f in (audit.findings or []) if f.get("penalty", 0) > 0]
    return (
        f"We ran a free check of your website ({_domain(lead.website)}) and it scored "
        f"{audit.overall} out of 100. We found {len(findings)} things that could make customers "
        "leave before they get in touch with you."
    )


def _weak_site_opening(lead: Lead, audit) -> str:
    lines = [f"Business: {lead.business_name or _domain(lead.website)}",
             f"Website: {_domain(lead.website)}",
             f"Score: {audit.overall}/100", "Confirmed problems:"]
    for f in (audit.findings or []):
        if f.get("penalty", 0) > 0:
            lines.append(f"- [{f.get('severity', '')}] {f.get('title', '')}. {f.get('detail', '')}")
    out = ai_notes._call(
        [{"role": "system", "content": OPENING_SYSTEM},
         {"role": "user", "content": "\n".join(lines[:16]) + "\n\nWrite the paragraph."}],
        temperature=0.4, max_tokens=200,
    )
    para = out or _weak_site_fallback(lead, audit)
    return f"My name is {sender_name()} from JamiiTek, based in Dar es Salaam. {para.strip()}"


def _dead_site_opening(lead: Lead) -> str:
    return (
        f"My name is {sender_name()} from JamiiTek, based in Dar es Salaam. We tried to open your "
        f"website ({_domain(lead.website)}) but it didn't load. A customer looking for you online "
        "lands on an error page and leaves."
    )


def _situation(lead: Lead):
    """(opening paragraph builder, benefits, has_site) or None if there's nothing to say."""
    if not lead.website:
        return (lambda: _no_site_opening(lead)), BENEFITS_NO_SITE, False
    audit = lead.latest_audit
    if audit and audit.ok and audit.overall is not None:
        return (lambda: _weak_site_opening(lead, audit)), BENEFITS_WEAK_SITE, True
    if audit and not audit.ok:
        return (lambda: _dead_site_opening(lead)), BENEFITS_WEAK_SITE, True
    return None


def _poster_url(lead: Lead) -> str:
    from .pipeline_board import poster_url
    return poster_url(lead)


def _site_url(lead: Lead) -> str:
    from .sites import site_url
    return site_url(lead)


def _site_line(site_url: str, *, has_site: bool) -> str:
    what = "a free sample of a new website" if has_site else "a free sample website"
    return f"We've prepared {what} for your business. You can view it here:\n\n{site_url}"


def _assemble(lead: Lead, opening: str, benefits, has_site: bool, channel: str) -> str:
    name = lead.business_name or _domain(lead.website)
    parts = [f"Hello, {name}!" if channel == "whatsapp" else f"Hello {name},", opening]
    site = _site_url(lead)
    sample = (_site_line(site, has_site=has_site) if site
              else _poster_line(_poster_url(lead), has_site=has_site))
    if sample:
        parts.append(sample)
    intro = "Your new website could have:" if has_site else "Your website could include:"
    parts.append(f"{intro}\n\n{_bullets(benefits)}")
    parts.append(_ask(channel))
    if channel == "whatsapp":
        parts.append(f"{sender_name()} · JamiiTek\n\nWhatsApp: {_our_phone()} · jamiitek.com")
    else:
        email = getattr(settings, "CONTACT_EMAIL", "info@jamiitek.com")
        parts.append(f"Best regards,\n{sender_name()}\nJamiiTek Digital Agency, Dar es Salaam\n"
                     f"WhatsApp: {_our_phone()}\nEmail: {email}\nwww.jamiitek.com")
    parts.append(OPT_OUT)
    return "\n\n".join(parts)


def compose(lead: Lead, *, channel: str) -> str:
    """The whole message for one channel, or '' if there's nothing to say."""
    situation = _situation(lead)
    if situation is None:
        return ""
    opening, benefits, has_site = situation
    return _assemble(lead, opening(), benefits, has_site, channel)


def draft_body(lead: Lead) -> str:
    """The WhatsApp message, or '' if there is nothing to say."""
    return compose(lead, channel="whatsapp")


def subject_for(lead: Lead) -> str:
    name = lead.business_name or _domain(lead.website)
    if lead.website:
        return f"{name}: a free check of your website"
    return f"{name}: a free sample website for your business"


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
    situation = _situation(lead)
    if situation is None:
        return []
    opening_fn, benefits, has_site = situation
    opening = opening_fn()          # one AI call per lead, shared by both channels
    poster = _site_url(lead) or _poster_url(lead)

    created = []
    if wa_number and lead.no_whatsapp:
        created.append(_sms_draft(lead, wa_number))
    elif wa_number:
        created.append(Outreach.objects.create(
            lead=lead, channel=Outreach.Channel.WHATSAPP, to_address=wa_number,
            body=_assemble(lead, opening, benefits, has_site, "whatsapp"), preview_url=poster,
        ))
    if email:
        created.append(Outreach.objects.create(
            lead=lead, channel=Outreach.Channel.EMAIL, to_address=email,
            subject=subject_for(lead), body=_assemble(lead, opening, benefits, has_site, "email"),
            preview_url=poster,
        ))
    if lead.status in (Lead.Status.DISCOVERED, Lead.Status.AUDITED, Lead.Status.PREVIEW_READY):
        lead.status = Lead.Status.DRAFTED
        lead.save(update_fields=["status", "updated_at"])
    return created


def sms_body(lead: Lead) -> str:
    """A short text for a number that isn't on WhatsApp: two SMS at most.
    William, Dec 28: "namba nyingi sio za WhatsApp"."""
    name = lead.business_name or _domain(lead.website)
    site = _site_url(lead)
    what = ("a new website" if lead.website else "your website")
    lines = [f"Hello {name}, I'm {sender_name()} from JamiiTek."]
    if site:
        lines.append(f"We've made a free sample of {what}: {site}")
    else:
        lines.append(f"We can make a free sample of {what}.")
    lines.append(f"Interested? Reply YES or call {_our_phone()}. Reply STOP to opt out.")
    return " ".join(lines)


def _sms_draft(lead: Lead, number: str) -> Outreach:
    return Outreach.objects.create(lead=lead, channel=Outreach.Channel.SMS, to_address=number,
                                   body=sms_body(lead), preview_url=_site_url(lead))


def call_script(lead: Lead) -> str:
    """What to say on a phone call, in a few lines."""
    name = lead.business_name or "biashara yenu"
    place = f" hapa {lead.city}" if lead.city else ""
    site = _site_url(lead)
    lines = [
        f"1. Habari, naongea na {name}? Mimi ni {sender_name()} kutoka JamiiTek, Dar es Salaam.",
        (f"2. Tumeiona biashara yenu kwenye ramani ya mtandaoni{place}, lakini hatukupata tovuti yenu."
         if not lead.website else
         f"2. Tumeikagua tovuti yenu na kuona mambo machache yanayowapotezea wateja."),
        "3. Tumewaandalia bure mfano wa tovuti ili mwone itakavyokuwa. Hamlipii chochote kuiona.",
        ("4. Niwatumie link kwa SMS au WhatsApp? Ni namba gani nzuri?" if site else
         "4. Niwatumie mfano huo kwa SMS au WhatsApp? Ni namba gani nzuri?"),
        "5. Wakisema hapana: Asante sana kwa muda wenu, siku njema. (Bonyeza 'Ameomba tusimtumie tena'.)",
    ]
    return "\n".join(lines)


def switch_to_sms(lead: Lead) -> list:
    """The number isn't on WhatsApp: drop its unsent WhatsApp draft and draft an
    SMS to the same number instead. Returns the new rows."""
    lead.no_whatsapp = True
    lead.save(update_fields=["no_whatsapp", "updated_at"])
    if lead.opted_out:
        return []
    numbers = list(lead.outreach.filter(channel=Outreach.Channel.WHATSAPP,
                                        status=Outreach.Status.DRAFT)
                   .values_list("to_address", flat=True))
    lead.outreach.filter(channel=Outreach.Channel.WHATSAPP, status=Outreach.Status.DRAFT).delete()
    number = (numbers[0] if numbers else "") or tz_mobile(lead.whatsapp) or tz_mobile(lead.phone)
    if not number or lead.outreach.filter(channel=Outreach.Channel.SMS).exists():
        return []
    created = [_sms_draft(lead, number)]
    if lead.status in (Lead.Status.DISCOVERED, Lead.Status.AUDITED, Lead.Status.PREVIEW_READY):
        lead.status = Lead.Status.DRAFTED
        lead.save(update_fields=["status", "updated_at"])
    return created


def send_link(outreach: Outreach) -> str:
    """wa.me, sms: or mailto link that opens the draft ready to send by hand."""
    if outreach.channel == Outreach.Channel.SMS and outreach.to_address:
        return f"sms:+{outreach.to_address}?body={quote(outreach.body)}"
    if outreach.channel == Outreach.Channel.WHATSAPP and outreach.to_address:
        return f"https://wa.me/{outreach.to_address}?text={quote(outreach.body)}"
    if outreach.channel == Outreach.Channel.EMAIL and outreach.to_address:
        return (f"mailto:{outreach.to_address}?subject={quote(outreach.subject)}"
                f"&body={quote(outreach.body)}")
    return ""
