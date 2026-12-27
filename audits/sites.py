"""Sample websites for leads: "this is your business online", opened at /mfano/<id>/.

Three ways a lead's sample site is made:
  - template: a zip William uploads in the admin (index.html plus its css, js,
    images). Its placeholders are filled with the business's own details when
    the page is opened.
  - ai: Groq writes one complete page for this business, from its name, kind,
    city and contacts only, when someone presses "Tovuti ya mfano: AI" (or the
    pipeline is set to ai). Links use placeholders, so numbers are always exact.
  - builtin: audits/site_templates/msingi.html, the default when no template
    suits (William, Dec 26: "Msingi kwanza, AI kwa kitufe"). It matches the
    studio poster. Every lead with a contact gets a site.

Placeholders (Kiswahili, English alias in brackets):
  {{jina}} (business_name)   {{aina}} (category)       {{mji}} (city)
  {{simu}} (phone)           {{simu_link}} (phone_url) {{whatsapp}} (whatsapp_number)
  {{whatsapp_link}} (whatsapp_url)  {{barua_pepe}} (email)  {{anwani}} (address)
  {{rangi}} (color)  {{herufi}} (initials)  {{mwaka}} (year)  {{kitufe}} (cta)
  {{ramani_link}} (map_url)  {{ramani_embed}} (map_embed_url)
  plus {{aina_mji}}, {{mji_kati}}, {{mji_au_tz}}, {{anwani_au_mji}}, {{aina_ndogo}}.
A block between <!--kama:barua_pepe--> and <!--/kama--> is kept only when that
value is known; <!--bila:barua_pepe-->...<!--/bila--> only when it is not.

The pages only ever show facts we hold. Pages are served with a sandbox
Content-Security-Policy (no same-origin), so a template's or AI page's code
can never read this site's cookies or admin session.
"""

from __future__ import annotations

import html
import io
import logging
import mimetypes
import posixpath
import re
import zipfile
from datetime import date
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from django.db import transaction
from django.db.models import F

from .models import Lead, LeadSite, PipelineState, SiteTemplate, TemplateFile

logger = logging.getLogger(__name__)

BUILTIN_PATH = Path(__file__).resolve().parent / "site_templates" / "msingi.html"
SANDBOX_CSP = ("sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox "
               "allow-top-navigation-by-user-activation allow-forms")

MAX_ZIP_BYTES = 15 * 1024 * 1024
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 30 * 1024 * 1024
MAX_FILES = 400
TEXT_TYPES = (".html", ".htm")

ALIASES = {
    "business_name": "jina", "category": "aina", "city": "mji", "phone": "simu",
    "phone_url": "simu_link", "whatsapp_number": "whatsapp", "whatsapp_url": "whatsapp_link",
    "email": "barua_pepe", "address": "anwani", "color": "rangi", "initials": "herufi",
    "year": "mwaka", "cta": "kitufe", "map_url": "ramani_link", "map_embed_url": "ramani_embed",
}
PLACEHOLDER = re.compile(r"\{\{\s*([a-zA-Z_]+)\s*\}\}")
IF_BLOCK = re.compile(r"<!--\s*kama:([a-z_]+)\s*-->(.*?)<!--\s*/kama\s*-->", re.S)
UNLESS_BLOCK = re.compile(r"<!--\s*bila:([a-z_]+)\s*-->(.*?)<!--\s*/bila\s*-->", re.S)


class TemplateError(ValueError):
    pass


# --- values ------------------------------------------------------------------

def _initials(name: str) -> str:
    letters = [w[0] for w in name.split() if w and w[0].isalnum()]
    return ("".join(letters[:2]) or "B").upper()


def _cta(label: str) -> str:
    label = (label or "").lower()
    table = (
        (("wageni", "hoteli", "lodge", "hosteli", "apartment", "malazi"), "Weka chumba"),
        (("mgahawa", "cafe", "chakula", "baa", "ice cream"), "Agiza sasa"),
        (("kliniki", "daktari", "hospitali", "afya", "dawa", "meno"), "Panga miadi"),
        (("shule", "chuo"), "Jiunge nasi"),
        (("duka",), "Tazama bidhaa"),
        (("fundi",), "Omba huduma"),
    )
    for words, cta in table:
        if any(w in label for w in words):
            return cta
    return "Wasiliana nasi"


def accent_for(lead: Lead) -> str:
    from .engine.preview import PALETTES
    from .studio import INDUSTRY_PALETTE
    return PALETTES.get(INDUSTRY_PALETTE.get(lead.industry, "default"), PALETTES["default"])["accent"]


def values_for(lead: Lead) -> dict:
    from .engine.discovery import tz_mobile
    from .outreach import category_label, pretty_phone
    name = lead.business_name or "Biashara yetu"
    kind = category_label(lead)
    city = lead.city or ""
    raw_phone = lead.whatsapp or lead.phone
    wa = tz_mobile(lead.whatsapp) or tz_mobile(lead.phone)
    digits = re.sub(r"\D", "", raw_phone or "")
    if digits.startswith("0") and len(digits) == 10:
        digits = "255" + digits[1:]
    hello = quote(f"Habari {name}, nimeiona tovuti yenu.")
    if lead.latitude is not None and lead.longitude is not None:
        lat, lon = lead.latitude, lead.longitude
        map_link = f"https://www.google.com/maps/search/?api=1&query={lat},{lon}"
        d = 0.006
        embed = ("https://www.openstreetmap.org/export/embed.html?bbox="
                 f"{lon - d},{lat - d},{lon + d},{lat + d}&layer=mapnik&marker={lat},{lon}")
    else:
        map_link = "https://www.google.com/maps/search/?api=1&query=" + quote(
            " ".join(p for p in (name, city or "Tanzania") if p))
        embed = ""
    return {
        "jina": name,
        "aina": kind,
        "aina_ndogo": (kind or "huduma").lower(),
        "mji": city,
        "mji_kati": f" · {city}" if city else "",
        "mji_au_tz": city or "Tanzania",
        "aina_mji": " · ".join(p for p in (kind, city) if p) or name,
        "simu": pretty_phone(raw_phone) if raw_phone else "",
        "simu_link": f"tel:+{digits}" if digits else "#mawasiliano",
        "whatsapp": wa,
        "whatsapp_link": f"https://wa.me/{wa}?text={hello}" if wa else (
            f"tel:+{digits}" if digits else "#mawasiliano"),
        "barua_pepe": lead.email or "",
        "anwani": lead.address or "",
        "anwani_au_mji": lead.address or city or "Tanzania",
        "rangi": accent_for(lead),
        "herufi": _initials(name),
        "mwaka": str(date.today().year),
        "kitufe": _cta(kind),
        "ramani_link": map_link,
        "ramani_embed": embed,
    }


def sample_values() -> dict:
    """Made-up business for previewing a template in the admin only."""
    return {
        "jina": "Mfano Guest House", "aina": "Nyumba ya wageni", "aina_ndogo": "nyumba ya wageni",
        "mji": "Arusha", "mji_kati": " · Arusha", "mji_au_tz": "Arusha",
        "aina_mji": "Nyumba ya wageni · Arusha", "simu": "0700 000 000",
        "simu_link": "tel:+255700000000", "whatsapp": "255700000000",
        "whatsapp_link": "https://wa.me/255700000000", "barua_pepe": "mfano@example.com",
        "anwani": "Barabara ya Mfano, Arusha", "anwani_au_mji": "Barabara ya Mfano, Arusha",
        "rangi": "#0369A1", "herufi": "MG", "mwaka": str(date.today().year),
        "kitufe": "Weka chumba",
        "ramani_link": "https://www.google.com/maps/search/?api=1&query=Arusha",
        "ramani_embed": "",
    }


def fill(text: str, values: dict) -> str:
    """Fill placeholders (escaped) and keep or drop the kama/bila blocks."""
    def known(key):
        return bool(values.get(ALIASES.get(key, key)))

    text = IF_BLOCK.sub(lambda m: m.group(2) if known(m.group(1)) else "", text)
    text = UNLESS_BLOCK.sub(lambda m: "" if known(m.group(1)) else m.group(2), text)

    def put(m):
        key = m.group(1).lower()
        key = ALIASES.get(key, key)
        if key not in values:
            return m.group(0)
        return html.escape(str(values[key]), quote=True)
    return PLACEHOLDER.sub(put, text)


# --- uploading templates -----------------------------------------------------

def read_zip(data: bytes) -> list[tuple[str, bytes]]:
    """Check an uploaded zip and return [(path, bytes)], index.html at the root."""
    if len(data) > MAX_ZIP_BYTES:
        raise TemplateError("Zip ni kubwa kuliko MB 15.")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise TemplateError("Faili hili si zip halali.")
    entries, total = [], 0
    for info in archive.infolist():
        if info.is_dir():
            continue
        name = info.filename.replace("\\", "/")
        parts = name.split("/")
        if name.startswith("/") or ".." in parts or re.match(r"^[A-Za-z]:", name):
            raise TemplateError(f"Njia hairuhusiwi ndani ya zip: {name}")
        if parts[0] == "__MACOSX" or any(p.startswith(".") for p in parts):
            continue
        if info.file_size > MAX_FILE_BYTES:
            raise TemplateError(f"Faili {name} ni kubwa kuliko MB 5.")
        total += info.file_size
        if total > MAX_TOTAL_BYTES:
            raise TemplateError("Mafaili yote kwa pamoja ni zaidi ya MB 30.")
        entries.append((name, info))
        if len(entries) > MAX_FILES:
            raise TemplateError(f"Zip ina mafaili zaidi ya {MAX_FILES}.")
    if not entries:
        raise TemplateError("Zip haina mafaili.")
    # One folder around everything (common when zipping a folder): drop it.
    tops = {n.split("/")[0] for n, _ in entries}
    strip = ""
    if len(tops) == 1 and all("/" in n for n, _ in entries):
        strip = tops.pop() + "/"
    files = [(n[len(strip):], archive.read(i)) for n, i in entries]
    if not any(p.lower() == "index.html" for p, _ in files):
        raise TemplateError("Zip lazima iwe na index.html kwenye mzizi wake.")
    return files


@transaction.atomic
def save_files(template: SiteTemplate, files: list[tuple[str, bytes]]) -> int:
    template.files.all().delete()
    rows = []
    for path, content in files:
        if path.lower() == "index.html":
            path = "index.html"
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        rows.append(TemplateFile(template=template, path=path[:300], content=content,
                                 content_type=ctype[:80], size=len(content)))
    TemplateFile.objects.bulk_create(rows)
    return len(rows)


def choose_template(lead: Lead):
    """The active template that suits this lead's group, used least so far."""
    for template in SiteTemplate.objects.filter(active=True).order_by("uses", "created_at"):
        if template.suits(lead.industry) and template.files.filter(path="index.html").exists():
            return template
    return None


# --- AI pages ----------------------------------------------------------------

AI_SYSTEM = """You build one complete, modern, premium single-page website in Kiswahili for a small Tanzanian business, as a sample to show its owner.

Output ONLY the HTML document, starting with <!DOCTYPE html>. No markdown, no explanation.

Design: mobile-first, polished, like a top agency's work. Sticky header with a logo mark (use {{herufi}} in a coloured square) and the name; a bold hero with a rich CSS gradient in the brand colour, eyebrow, big headline, one short line and two buttons; sections for what customers can do (3 or 4 cards with inline SVG icons), where to find them (with a map button), and contact; a closing call-to-action band; footer; a floating WhatsApp button. Use CSS only (inline <style>), Google Fonts allowed (Sora and Inter). No <script>, no images from the internet, no iframes, no forms.

Content rules (strict):
- Use ONLY the facts given. Never invent prices, ratings, reviews, testimonials, awards, years in business, opening hours, staff, room counts, menu items, certificates or numbers of customers.
- Describe what a customer can do on the site (contact, find the place, ask about services) in neutral words. No superlatives about the business ("bora zaidi", "namba moja").
- Do not mention prices (bei), photos, galleries, room or product pages, menus, booking systems or anything else the page does not actually have.
- Every main call-to-action button, including the one that shows {{kitufe}}, links to {{whatsapp_link}}. Only a button that says Ramani, Njia or Mahali links to {{ramani_link}}. A call button links to {{simu_link}}.
- Icons: simple, clean inline SVG paths (24x24 viewBox, fill="currentColor"), recognisable: phone, chat bubble, map pin, star, calendar.
- Use these exact placeholders and no other way of writing these values: {{jina}} name, {{aina}} kind, {{mji_au_tz}} city, {{simu}} phone shown, {{simu_link}} phone href, {{whatsapp_link}} WhatsApp href, {{ramani_link}} map href, {{kitufe}} main button text, {{rangi}} brand colour (CSS), {{mwaka}} year, {{herufi}} initials. Only if an email is given, show {{barua_pepe}} with href mailto:{{barua_pepe}}.
- Put a thin top ribbon: "Mfano wa tovuti ulioandaliwa bure na JamiiTek kwa {{jina}}" and in the footer "Tovuti hii ni mfano ulioandaliwa na JamiiTek · jamiitek.com".
- All visible text in natural, simple Kiswahili."""

SCRIPT_RE = re.compile(r"<script\b.*?</script\s*>|<script\b[^>]*/?>", re.S | re.I)
BLOCKED_TAG_RE = re.compile(r"</?(iframe|object|embed|form|base|meta\s+http-equiv)\b[^>]*>", re.I)
ON_ATTR_RE = re.compile(r"\s+on[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.I)
JS_URL_RE = re.compile(r"(href|src)\s*=\s*([\"'])\s*javascript:[^\"']*\2", re.I)


def clean_ai_html(raw: str) -> str:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text)
    start = text.lower().find("<!doctype html")
    if start < 0:
        start = text.lower().find("<html")
    if start < 0:
        return ""
    text = text[start:]
    end = text.lower().rfind("</html>")
    if end >= 0:
        text = text[:end + 7]
    text = SCRIPT_RE.sub("", text)
    text = BLOCKED_TAG_RE.sub("", text)
    text = ON_ATTR_RE.sub("", text)
    text = JS_URL_RE.sub(r'\1=\2#\2', text)
    if len(text) < 2500 or "{{jina}}" not in text.replace(" ", ""):
        return ""
    return text


def ai_html(lead: Lead) -> str:
    """Ask Groq for a page. Returns cleaned HTML with placeholders, or ''."""
    from .engine import ai_notes
    v = values_for(lead)
    facts = [f"Jina: {v['jina']}", f"Aina ya biashara: {v['aina'] or 'haijulikani'}",
             f"Mji: {v['mji_au_tz']}", f"Rangi ya chapa: {v['rangi']}",
             f"Kitufe kikuu: {v['kitufe']}",
             f"Ina simu: {'ndiyo' if v['simu'] else 'hapana'}",
             f"Ina WhatsApp: {'ndiyo' if v['whatsapp'] else 'hapana'}",
             f"Ina barua pepe: {'ndiyo' if v['barua_pepe'] else 'hapana'}"]
    raw = ai_notes._call(
        [{"role": "system", "content": AI_SYSTEM},
         {"role": "user", "content": "\n".join(facts) + "\n\nTengeneza ukurasa."}],
        temperature=0.6, max_tokens=7000, timeout=120,
    )
    return clean_ai_html(raw or "")


# --- making and showing sites ------------------------------------------------

def _ai_ready() -> bool:
    import os
    return bool(os.environ.get("GROQ_API_KEY"))


def needs_ai(lead: Lead, source: str) -> bool:
    """Would make_site() call Groq for this lead? Only when AI was asked for."""
    return source == "ai" and _ai_ready()


def make_site(lead: Lead, *, source: str = "auto") -> LeadSite | None:
    """Make (or remake, same link) the lead's sample site.

    source: auto or template (a template that suits, else builtin), ai (AI,
    else builtin), builtin, or off. Returns the LeadSite, or None when off.
    """
    if source == "off":
        return None
    template, html_text, kind = None, "", LeadSite.Source.BUILTIN
    if source in ("auto", "template"):
        template = choose_template(lead)
        if template:
            kind = LeadSite.Source.TEMPLATE
    if source == "ai" and _ai_ready():
        html_text = ai_html(lead)
        if html_text:
            kind = LeadSite.Source.AI
    site, _ = LeadSite.objects.update_or_create(
        lead=lead, defaults={"source": kind, "template": template, "html": html_text})
    if template:
        SiteTemplate.objects.filter(pk=template.pk).update(uses=F("uses") + 1)
    return site


OWN_NOTE = "lead:"      # SiteTemplate.note of code uploaded for one lead only


def own_site(lead: Lead, files: dict) -> LeadSite:
    """Code William wrote for this one business (William, Dec 27: "nataka
    niwaandalie code na kuweka kwenye ile website ya sample"). It is stored as a
    switched-off template, so no other lead ever gets it, and the lead's sample
    site keeps its link. Placeholders such as {{jina}} still work."""
    note = f"{OWN_NOTE}{lead.pk}"
    template = SiteTemplate.objects.filter(note=note).first()
    if template is None:
        template = SiteTemplate.objects.create(
            name=f"{lead.business_name or 'Biashara'} (ya biashara hii tu)"[:120],
            groups="zote", active=False, note=note)
    save_files(template, files)
    site, _ = LeadSite.objects.update_or_create(
        lead=lead, defaults={"source": LeadSite.Source.TEMPLATE, "template": template,
                             "html": ""})
    return site


def site_url(lead: Lead) -> str:
    from .pipeline_board import base_url
    try:
        site = lead.site
    except LeadSite.DoesNotExist:
        return ""
    return f"{base_url()}/mfano/{site.pk}/"


def _og_tags(lead: Lead) -> str:
    from .pipeline_board import poster_url
    name = html.escape(lead.business_name or "Biashara", quote=True)
    tags = [
        '<meta name="robots" content="noindex, nofollow">',
        f'<meta property="og:title" content="{name} · Mfano wa tovuti">',
        '<meta property="og:description" content="Mfano wa tovuti ulioandaliwa bure na JamiiTek.">',
        '<meta property="og:type" content="website">',
    ]
    image = poster_url(lead)
    if image:
        tags.append(f'<meta property="og:image" content="{html.escape(image, quote=True)}">')
    return "\n".join(tags)


def _inject_head(page: str, extra: str) -> str:
    m = re.search(r"<head[^>]*>", page, re.I)
    if m:
        return page[:m.end()] + "\n" + extra + page[m.end():]
    return extra + page


def _template_file(template: SiteTemplate, asset: str):
    path = posixpath.normpath(asset or "index.html").lstrip("/")
    if path in ("", "."):
        path = "index.html"
    if path.endswith("/"):
        path += "index.html"
    row = template.files.filter(path=path).first()
    if row is None and not posixpath.splitext(path)[1]:
        row = template.files.filter(path=posixpath.join(path, "index.html")).first()
    return row


def render(site: LeadSite, asset: str = "") -> tuple[bytes, str] | None:
    """Bytes and content type for a page or file of a lead's site, or None."""
    lead = site.lead
    values = values_for(lead)
    if site.source == LeadSite.Source.TEMPLATE and site.template_id:
        row = _template_file(site.template, asset)
        if row is None:
            return None
        data = bytes(row.content)
        if row.path.lower().endswith(TEXT_TYPES):
            page = fill(data.decode("utf-8", errors="replace"), values)
            if row.path == "index.html":
                page = _inject_head(page, _og_tags(lead))
            return page.encode("utf-8"), "text/html; charset=utf-8"
        return data, row.content_type
    if asset:
        return None
    page = site.html if site.source == LeadSite.Source.AI and site.html else \
        BUILTIN_PATH.read_text(encoding="utf-8")
    page = _inject_head(fill(page, values), _og_tags(lead))
    return page.encode("utf-8"), "text/html; charset=utf-8"


def render_sample(template: SiteTemplate, asset: str = "") -> tuple[bytes, str] | None:
    row = _template_file(template, asset)
    if row is None:
        return None
    data = bytes(row.content)
    if row.path.lower().endswith(TEXT_TYPES):
        return fill(data.decode("utf-8", errors="replace"), sample_values()).encode("utf-8"), \
            "text/html; charset=utf-8"
    return data, row.content_type


def state_source() -> str:
    state = PipelineState.objects.filter(pk=1).first()
    return state.site_source if state else "auto"
