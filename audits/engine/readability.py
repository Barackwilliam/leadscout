"""Can we judge this page from its HTML at all?

William, Dec 27: a scan of youtube.com scored 59 with "not built for phones",
"no way to contact the business" and "no images at all". None of that is true:
YouTube builds its page with JavaScript, and big sites hand robots (and servers
in Europe, where ours runs) an empty shell or a cookie wall. The free scanner
reads raw HTML only, so on such pages it must not invent problems.

  blocked_reason(fr)  a cookie wall or robot check: we saw no real page at all
  js_built(fr)        the visible page is drawn by JavaScript after loading
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from bs4 import BeautifulSoup

WALL_TITLES = re.compile(
    r"before you continue|kabla hujaendelea|just a moment|attention required|access denied"
    r"|verify you are (a )?human|are you a robot|security check|checking your browser"
    r"|consent|cookie(s)? (settings|preferences)|request blocked|forbidden",
    re.I,
)
WALL_MARKERS = re.compile(
    r"cf-browser-verification|challenges\.cloudflare\.com|/cdn-cgi/challenge-platform"
    r"|enable javascript and cookies to continue|please enable cookies|captcha-delivery"
    r"|perimeterx|px-captcha|_Incapsula_Resource|datadome",
    re.I,
)
SPA_ROOTS = re.compile(
    r"<(div|ytd-app|app-root)[^>]+id=[\"'](root|app|__next|__nuxt|svelte|main-app)[\"'][^>]*>\s*</"
    r"|<ytd-app\b|<app-root\b|ng-version=|__NEXT_DATA__|window\.__NUXT__|ytInitialData"
    r"|data-reactroot",
    re.I,
)
SCRIPT_RE = re.compile(r"<script\b[^>]*>(.*?)</script>", re.I | re.S)

THIN_WORDS = 120


def visible_words(html: str) -> int:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    return len(soup.get_text(" ", strip=True).split())


def blocked_reason(fr) -> str:
    host = (urlparse(fr.url).hostname or "").lower()
    if host.startswith("consent.") or "/consent" in urlparse(fr.url).path.lower()[:20]:
        return "cookie"
    html = fr.html or ""
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    title = (m.group(1) if m else "").strip()
    words = visible_words(html)
    if WALL_MARKERS.search(html) and words < 400:
        return "robot"
    if title and WALL_TITLES.search(title) and words < 400:
        return "cookie" if re.search(r"consent|cookie|before you continue|kabla", title, re.I) \
            else "robot"
    if fr.status_code in (401, 403, 429, 503) and words < 150:
        return "robot"
    return ""


def js_built(fr) -> bool:
    html = fr.html or ""
    if not html:
        return False
    words = visible_words(html)
    if words >= THIN_WORDS:
        return False
    script_bytes = sum(len(s) for s in SCRIPT_RE.findall(html))
    return bool(SPA_ROOTS.search(html)) or script_bytes > len(html) * 0.5


def richer(first, second) -> bool:
    """Is the second look a better page than the first?"""
    if second is None:
        return False
    if blocked_reason(second):
        return False
    if blocked_reason(first):
        return True
    return visible_words(second.html) > visible_words(first.html)


# Findings that need the visible page. On a JavaScript-built page the raw HTML
# lacks the content, so these would be false alarms.
CONTENT_CODES = {
    "no_images", "missing_alt", "legacy_images", "no_lazy_loading", "empty_page",
    "thin_content", "no_contact_method", "phone_not_clickable", "no_whatsapp", "no_social",
    "no_h1", "many_h1", "aging_copyright", "stale_copyright",
}
