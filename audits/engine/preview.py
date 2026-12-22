"""
Before/after hero generation.

The whole economic argument of this project sits in this file. Building a full
mockup for every lead is what makes the carousel version lose money. This builds
one fold - enough to prove you can do the job, cheap enough to send to fifty
people.

Key idea: the "after" is built from *their own* assets. Their business name,
their phone number, their services, their hero photo. A generic template with
their name pasted in reads as spam. Their own photo in a modern layout reads as
"someone actually looked at my business".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from . import ai_notes

# Palettes by industry. Not decoration - a plumber and a dental clinic should
# not get the same colours, and picking one generic scheme is what makes
# generated mockups feel generated.
PALETTES = {
    "trade":     {"ink": "#12181D", "accent": "#C2410C", "wash": "#F5F2ED", "soft": "#5B6169"},
    "health":    {"ink": "#10201E", "accent": "#0F766E", "wash": "#F2F6F4", "soft": "#4F5F5C"},
    "legal":     {"ink": "#161A24", "accent": "#1E3A8A", "wash": "#F4F5F8", "soft": "#565C6B"},
    "food":      {"ink": "#1C1410", "accent": "#B45309", "wash": "#FAF6F0", "soft": "#6B5D50"},
    "retail":    {"ink": "#15131A", "accent": "#7C3AED", "wash": "#F6F4F9", "soft": "#5D5866"},
    "tourism":   {"ink": "#0F1A20", "accent": "#0369A1", "wash": "#F1F6F9", "soft": "#4E5C64"},
    "beauty":    {"ink": "#1E1418", "accent": "#BE185D", "wash": "#FAF3F6", "soft": "#6B5860"},
    "education": {"ink": "#141A17", "accent": "#15803D", "wash": "#F3F7F4", "soft": "#535E57"},
    "default":   {"ink": "#14181F", "accent": "#0F766E", "wash": "#F4F4F2", "soft": "#585E66"},
}

# Word boundaries matter here: without them "spa" matches inside other words and
# a software site gets a beauty-salon palette. Every short token is anchored.
INDUSTRY_HINTS = {
    "trade":     r"\b(plumb\w*|electric\w*|repairs?|garage|mechanic\w*|construction|"
                 r"welding|carpent\w*|hardware|contractors?|engineering)\b",
    "health":    r"\b(clinics?|dental|dentist|medical|hospital|pharmacy|health\w*|"
                 r"doctors?|laboratory|diagnostics?)\b",
    "legal":     r"\b(advocates?|law|legal|attorneys?|notary|auditors?|accounting|"
                 r"consultanc\w*|insurance)\b",
    "food":      r"\b(restaurants?|cafe|caterers?|catering|bakery|kitchen|grill|"
                 r"bar|hotel|cuisine)\b",
    "retail":    r"\b(shops?|stores?|mart|supplies|electronics|furniture|boutique|"
                 r"market)\b",
    "tourism":   r"\b(safaris?|tours?|travel|adventures?|lodge|beach|expeditions?|"
                 r"holidays?|tourism)\b",
    "beauty":    r"\b(salon|spa|beauty|hair|cosmetics?|skincare|barber|nails)\b",
    "education": r"\b(schools?|academy|college|training|institute|tuition|learning|"
                 r"education)\b",
}

GENERIC_NAV = re.compile(
    r"^(home|about|about us|contact|contact us|services|gallery|blog|news|faq|"
    r"privacy|terms|login|register|cart|shop|menu|search|more)$", re.I
)


@dataclass
class Brand:
    """Everything we can honestly learn about a business from its own homepage."""
    name: str = ""
    tagline: str = ""
    phone: str = ""
    whatsapp: str = ""
    email: str = ""
    services: List[str] = field(default_factory=list)
    hero_image: str = ""
    logo: str = ""
    industry: str = "default"
    city: str = ""

    @property
    def palette(self) -> dict:
        return PALETTES.get(self.industry, PALETTES["default"])


# --------------------------------------------------------------------------

def _abs(base: str, src: str) -> str:
    if not src:
        return ""
    src = src.strip()
    if src.startswith("data:"):
        return ""
    return urljoin(base, src)


def _guess_industry(text: str) -> str:
    lowered = text.lower()[:6000]
    best, best_hits = "default", 0
    for industry, pattern in INDUSTRY_HINTS.items():
        hits = len(re.findall(pattern, lowered))
        if hits > best_hits:
            best, best_hits = industry, hits
    return best if best_hits >= 2 else "default"


def extract_brand(fetch_result, *, known_name: str = "") -> Brand:
    """Pull the real details off their page. Never invent any of these - a
    wrong phone number in a mockup destroys the pitch instantly."""
    soup = BeautifulSoup(fetch_result.html, "html.parser")
    base = fetch_result.url
    brand = Brand()

    # Name: og:site_name is usually cleanest, then title minus the tagline half.
    og_site = soup.find("meta", attrs={"property": "og:site_name"})
    if og_site and og_site.get("content"):
        brand.name = og_site["content"].strip()
    elif known_name:
        brand.name = known_name
    else:
        title = soup.find("title")
        raw = title.get_text(strip=True) if title else ""
        brand.name = re.split(r"\s*[|\-–—:]\s*", raw)[0].strip() if raw else ""
    brand.name = brand.name[:80]

    # Tagline: the h1 if it isn't just the business name again.
    h1 = soup.find("h1")
    if h1:
        text = h1.get_text(" ", strip=True)
        if text and text.lower() != brand.name.lower() and len(text) < 140:
            brand.tagline = text

    # Contact details - taken verbatim, never guessed.
    tel = soup.find("a", href=re.compile(r"^tel:", re.I))
    if tel:
        brand.phone = tel["href"].split(":", 1)[1].strip()[:32]

    wa = soup.find("a", href=re.compile(r"wa\.me/|api\.whatsapp\.com", re.I))
    if wa:
        found = re.search(r"(\d{9,15})", wa["href"])
        if found:
            brand.whatsapp = found.group(1)

    mail = soup.find("a", href=re.compile(r"^mailto:", re.I))
    if mail:
        brand.email = mail["href"].split(":", 1)[1].split("?")[0].strip()[:120]

    # Services: their own section headings, minus navigation boilerplate.
    seen = set()
    for tag in soup.find_all(["h2", "h3"]):
        text = tag.get_text(" ", strip=True)
        if not text or len(text) > 60 or GENERIC_NAV.match(text):
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        brand.services.append(text)
        if len(brand.services) >= 6:
            break

    # Hero image: og:image first, else the largest-looking img on the page.
    og_img = soup.find("meta", attrs={"property": "og:image"})
    if og_img and og_img.get("content"):
        brand.hero_image = _abs(base, og_img["content"])
    if not brand.hero_image:
        for img in soup.find_all("img"):
            src = img.get("src") or ""
            if re.search(r"logo|icon|sprite|avatar|badge|flag", src, re.I):
                continue
            candidate = _abs(base, src)
            if candidate:
                brand.hero_image = candidate
                break

    for img in soup.find_all("img"):
        if re.search(r"logo", (img.get("src") or "") + (img.get("alt") or ""), re.I):
            brand.logo = _abs(base, img["src"])
            break

    plain = soup.get_text(" ", strip=True)
    brand.industry = _guess_industry(f"{brand.name} {plain}")

    for city in ("Dar es Salaam", "Arusha", "Mwanza", "Dodoma", "Zanzibar",
                 "Mbeya", "Moshi", "Tanga", "Morogoro"):
        if re.search(city, plain, re.I):
            brand.city = city
            break

    return brand


# --------------------------------------------------------------------------

COPY_SYSTEM = """You write homepage hero copy for small business websites.

Return ONLY a JSON object, no markdown fences, no explanation. Keys:
  headline    - under 9 words, states what the business does for the customer
  subheadline - one sentence, under 22 words, concrete and specific
  cta         - 2-4 words, an action (e.g. "Get a quote", "Book a visit")
  services    - array of exactly 3 objects with "title" (2-4 words) and
                "detail" (under 12 words)

Rules:
- Use only facts given. Never invent prices, years in business, awards,
  certifications, staff numbers or guarantees.
- Write for the customer, not about the company. "Your car, fixed today"
  beats "We are committed to excellence".
- No exclamation marks. No "leading provider". No "one-stop shop".
- If the business is Tanzanian, write plain English a local customer reads
  easily. Do not use Swahili unless the source material is in Swahili.
"""


def write_copy(brand: Brand, **kw) -> dict:
    """Ask the model for hero copy. Falls back to something honest built from
    their own words if the API is unavailable."""
    facts = (
        f"Business name: {brand.name or 'unknown'}\n"
        f"Industry: {brand.industry}\n"
        f"City: {brand.city or 'unknown'}\n"
        f"Their own headline: {brand.tagline or 'none found'}\n"
        f"Their own section headings: {', '.join(brand.services[:6]) or 'none found'}\n\n"
        "Write the hero copy."
    )
    raw = ai_notes._call(
        [{"role": "system", "content": COPY_SYSTEM},
         {"role": "user", "content": facts}],
        temperature=0.5, max_tokens=500, **kw
    )

    if raw:
        import json
        cleaned = raw.replace("```json", "").replace("```", "").strip()
        try:
            data = json.loads(cleaned)
            if data.get("headline"):
                return _normalise_copy(data, brand)
        except ValueError:
            pass

    return _fallback_copy(brand)


def _normalise_copy(data: dict, brand: Brand) -> dict:
    services = []
    for item in (data.get("services") or [])[:3]:
        if isinstance(item, dict) and item.get("title"):
            services.append({
                "title": str(item["title"])[:40],
                "detail": str(item.get("detail", ""))[:70],
            })
    while len(services) < 3 and brand.services:
        nxt = brand.services[len(services)] if len(services) < len(brand.services) else ""
        if not nxt:
            break
        services.append({"title": nxt[:40], "detail": ""})

    return {
        "headline": str(data.get("headline", ""))[:80],
        "subheadline": str(data.get("subheadline", ""))[:180],
        "cta": str(data.get("cta", "Get in touch"))[:24],
        "services": services,
    }


def _fallback_copy(brand: Brand) -> dict:
    where = f" in {brand.city}" if brand.city else ""
    name = brand.name or "this business"
    return {
        "headline": brand.tagline[:80] or f"{name}{where}",
        "subheadline": (
            f"Get in touch and we'll take it from there."
            if not brand.services else
            f"{', '.join(brand.services[:3])} — and more."
        )[:180],
        "cta": "Get in touch",
        "services": [{"title": s[:40], "detail": ""} for s in brand.services[:3]],
    }


# --------------------------------------------------------------------------

# WordPress runs a free screenshot service with no key and no account. Good
# enough for a "before" thumbnail, and it means no Playwright on the server.
MSHOTS = "https://s.wordpress.com/mshots/v1/{url}?w=1200&h=900"


def before_screenshot_url(site_url: str) -> str:
    from urllib.parse import quote
    return MSHOTS.format(url=quote(site_url, safe=""))


def build(fetch_result, *, known_name: str = "", contact_whatsapp: str = "",
          contact_email: str = "") -> dict:
    """Everything the preview template needs, in one dict."""
    brand = extract_brand(fetch_result, known_name=known_name)
    copy = write_copy(brand)
    return {
        "brand": brand,
        "copy": copy,
        "palette": brand.palette,
        "before_url": before_screenshot_url(fetch_result.url),
        "site_url": fetch_result.url,
        "domain": urlparse(fetch_result.url).hostname or "",
        "contact_whatsapp": contact_whatsapp,
        "contact_email": contact_email,
    }
