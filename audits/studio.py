"""
Talks to JamiiTek Studio for a sample poster to show a hot lead.

Studio renders the poster (POST /api/pitch-poster/ with the header
X-Pitch-Key); LeadScout keeps the JPEG and serves it at an unguessable link,
/pitch/<id>.jpg, that can go in a message. When STUDIO_PITCH_URL or
STUDIO_PITCH_KEY is empty this does nothing.
"""

from __future__ import annotations

import logging

import requests
from django.conf import settings

from .engine.preview import PALETTES
from .models import Lead, PitchPoster

logger = logging.getLogger(__name__)

TIMEOUT = 60      # studio may be asleep and need to wake
INDUSTRY_PALETTE = {
    "hotels": "tourism", "food": "food", "health": "health", "shops": "retail",
    "offices": "legal", "schools": "education", "trades": "trade",
}
TAGLINES = {
    "hotels": "Vyumba safi na huduma ya kirafiki",
    "food": "Chakula kitamu, huduma ya haraka",
    "health": "Huduma ya afya unayoiamini",
    "shops": "Bidhaa bora kwa bei nzuri",
    "offices": "Huduma za kitaalamu kwa biashara yako",
    "schools": "Elimu bora kwa mtoto wako",
    "trades": "Kazi bora, kwa wakati",
}


def configured() -> bool:
    return bool(getattr(settings, "STUDIO_PITCH_URL", "") and getattr(settings, "STUDIO_PITCH_KEY", ""))


def poster_text(lead: Lead) -> dict:
    tagline = TAGLINES.get(lead.industry, "Sasa unapatikana mtandaoni")
    if lead.city:
        tagline = f"{tagline} - {lead.city}"
    phone = lead.whatsapp or lead.phone
    if phone.startswith("255") and len(phone) == 12:
        phone = "0" + phone[3:]
    cta = f"Piga au WhatsApp: {phone}" if phone else "Tutembelee leo"
    palette = PALETTES.get(INDUSTRY_PALETTE.get(lead.industry, "default"), PALETTES["default"])
    return {
        "headline": (lead.business_name or "Biashara yako")[:80],
        "subtext": tagline[:140],
        "call_to_action": cta[:60],
        "brand_color": palette["accent"],
        "size": "square",
    }


def make_poster(lead: Lead):
    """Ask Studio for a poster and store it. Returns the PitchPoster or None."""
    if not configured():
        return None
    url = settings.STUDIO_PITCH_URL.rstrip("/") + "/api/pitch-poster/"
    try:
        resp = requests.post(url, json=poster_text(lead), timeout=TIMEOUT,
                             headers={"X-Pitch-Key": settings.STUDIO_PITCH_KEY})
    except requests.RequestException as exc:
        logger.warning("Studio poster call failed: %s", exc.__class__.__name__)
        return None
    if resp.status_code != 200 or not resp.headers.get("Content-Type", "").startswith("image/"):
        logger.warning("Studio poster returned %s", resp.status_code)
        return None
    if len(resp.content) > 2_000_000:
        logger.warning("Studio poster too large (%d bytes)", len(resp.content))
        return None
    return PitchPoster.objects.create(lead=lead, image=resp.content,
                                      content_type=resp.headers["Content-Type"][:40])
