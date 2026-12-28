"""Find a business's own photos on its website.

William, Dec 28 2026: "Je scan haiwezi kuchukua na picha zao ili tuzitumie
kwenye kujenga website zao za demo badala ya kutumia zile za unsplash..?"

The sample site we build for a business should show its own rooms, food or
shop where its website has them. This reads the page we already fetched and
keeps the images that look like real photos: big enough, not a logo, icon,
sprite, badge or social button, and not an SVG or GIF. Nothing is downloaded
here; the addresses point at the business's own site.
"""
from __future__ import annotations

import re
from typing import List
from urllib.parse import urljoin, urlparse

MAX_PHOTOS = 12
MIN_SIDE = 300          # pixels, when the page tells us the size

SKIP_WORDS = (
    "logo", "icon", "favicon", "sprite", "avatar", "placeholder", "loader",
    "loading", "spinner", "pixel", "badge", "flag", "banner-ad", "whatsapp",
    "facebook", "instagram", "twitter", "tiktok", "youtube", "linkedin",
    "google-play", "app-store", "appstore", "playstore", "payment", "visa",
    "mastercard", "mpesa", "tripadvisor", "booking-com", "emoji", "arrow",
    "button", "blank", "spacer", "transparent", "gravatar", "captcha",
)
SKIP_HOSTS = (
    "facebook.com", "fbcdn.net", "google-analytics.com", "googletagmanager.com",
    "doubleclick.net", "gravatar.com", "wp.com/latex", "maps.googleapis.com",
    "maps.gstatic.com", "tripadvisor.com", "bing.com", "pinterest.com",
)
PHOTO_EXT = (".jpg", ".jpeg", ".png", ".webp", ".avif")
BG_URL = re.compile(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)", re.I)


def _largest_from_srcset(srcset: str) -> str:
    best, best_w = "", -1
    for part in srcset.split(","):
        bits = part.strip().split()
        if not bits:
            continue
        width = 0
        if len(bits) > 1 and bits[1].lower().endswith("w"):
            try:
                width = int(bits[1][:-1])
            except ValueError:
                width = 0
        if width > best_w:
            best, best_w = bits[0], width
    return best


def _too_small(tag) -> bool:
    for attr in ("width", "height"):
        value = (tag.get(attr) or "").strip().lower().replace("px", "")
        if value.isdigit() and int(value) < MIN_SIDE:
            return True
    return False


def _looks_like_photo(url: str) -> bool:
    if not url or url.startswith("data:"):
        return False
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    host = parsed.netloc.lower()
    if any(h in host or h in url.lower() for h in SKIP_HOSTS):
        return False
    path = parsed.path.lower()
    if path.endswith((".svg", ".gif", ".ico")):
        return False
    name = path.rsplit("/", 1)[-1]
    if any(word in name or word in path for word in SKIP_WORDS):
        return False
    # Image services often have no extension; keep those, drop other files.
    ext = "." + name.rsplit(".", 1)[-1] if "." in name else ""
    return ext in PHOTO_EXT or ext == ""


def find_photos(soup, base_url: str, limit: int = MAX_PHOTOS) -> List[str]:
    """Return up to `limit` absolute photo URLs from the page, best first."""
    found: List[str] = []
    seen = set()

    def add(raw: str):
        if not raw or len(found) >= limit:
            return
        url = urljoin(base_url, raw.strip())
        key = url.split("?", 1)[0]
        if key in seen or not _looks_like_photo(url):
            return
        seen.add(key)
        found.append(url)

    # The picture the site itself chose for sharing is usually its best one.
    for prop in ("og:image", "og:image:url", "twitter:image"):
        meta = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
        if meta and meta.get("content"):
            add(meta["content"])

    for img in soup.find_all("img"):
        if _too_small(img):
            continue
        alt = (img.get("alt") or "").lower()
        if any(word in alt for word in ("logo", "icon")):
            continue
        cls = " ".join(img.get("class") or []).lower()
        if any(word in cls for word in ("logo", "icon", "avatar", "emoji")):
            continue
        src = ""
        for attr in ("data-srcset", "srcset"):
            if img.get(attr):
                src = _largest_from_srcset(img[attr])
                break
        src = src or img.get("data-src") or img.get("data-lazy-src") or img.get("src") or ""
        add(src)

    for source in soup.select("picture source[srcset]"):
        add(_largest_from_srcset(source["srcset"]))

    # Hero and gallery pictures are often CSS backgrounds.
    for tag in soup.find_all(style=True):
        for raw in BG_URL.findall(tag["style"]):
            add(raw)
    for tag in soup.find_all(attrs={"data-bg": True}):
        add(tag["data-bg"])

    return found
