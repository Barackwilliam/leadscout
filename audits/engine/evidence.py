"""
Photo evidence: a real phone screenshot of the site, with each problem marked
on it.

Google PageSpeed Insights (free, needs only the PAGESPEED_API_KEY we already
have) loads the page in a real Chrome that pretends to be a mid-range Android
phone, then returns a full-page screenshot plus the position of every element
its checks complain about. We turn that into:

  image   the screenshot bytes (WebP or JPEG, as Google sent it)
  marks   numbered boxes on the screenshot, each with one or more plain-language
          captions and the finding codes from heuristics.py it backs up
  notes   page-wide problems that have no single element (slow, not built for
          phones, heavy on data bundles)

Nothing here touches the database or the network except fetch_lighthouse().
extract() is a pure function so it is easy to test with a saved response.
"""

from __future__ import annotations

import base64
import binascii
import logging
from dataclasses import dataclass, field
from typing import Optional

import requests

from .pagespeed import ENDPOINT, TIMEOUT

logger = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_MARKS = 8
# The same kind of problem is pointed at twice at most; after that it is
# clear, and more pins would only hide the other problems.
MAX_PER_KIND = 2
# Picture savings smaller than this are not worth a pin.
MIN_WASTED_BYTES = 60 * 1024

# Lighthouse check -> how we explain it on the photo.
#   key      groups checks that say the same thing (one caption per element)
#   rank     lower = more important, decides the order of the numbers
#   codes    heuristics.py finding codes this check is evidence for
# Captions are templates; {kb} is filled from the check's own numbers.
CHECKS = {
    "largest-contentful-paint-element": dict(
        key="slowest", rank=1, codes=["slow_html", "heavy_html", "render_blocking"],
        caption="This is the last big part of the page to appear on a phone{lcp}."),
    "image-alt": dict(
        key="alt", rank=4, codes=["missing_alt"],
        caption="Google can't tell what this picture shows: it has no description."),
    "uses-responsive-images": dict(
        key="heavy_img", rank=2, codes=["legacy_images", "heavy_html"],
        caption="This picture is much bigger than the screen needs{kb}."),
    "uses-optimized-images": dict(
        key="heavy_img", rank=2, codes=["legacy_images", "heavy_html"],
        caption="This picture is much bigger than the screen needs{kb}."),
    "modern-image-formats": dict(
        key="heavy_img", rank=2, codes=["legacy_images", "heavy_html"],
        caption="This picture is much bigger than the screen needs{kb}."),
    "image-delivery-insight": dict(
        key="heavy_img", rank=2, codes=["legacy_images", "heavy_html"],
        caption="This picture is much bigger than the screen needs{kb}."),
    "offscreen-images": dict(
        key="lazy", rank=5, codes=["no_lazy_loading"],
        caption="This picture downloads even before anyone scrolls down to it."),
    "color-contrast": dict(
        key="contrast", rank=3, codes=[],
        caption="Hard to read: the text colour is too close to the background."),
    "font-size": dict(
        key="small_text", rank=3, codes=["fixed_viewport", "no_viewport"],
        caption="This text is too small to read on a phone without zooming."),
    "target-size": dict(
        key="tap", rank=4, codes=["zoom_blocked", "fixed_viewport"],
        caption="Too small to tap with a finger: people will press the wrong thing."),
    "tap-targets": dict(
        key="tap", rank=4, codes=["zoom_blocked", "fixed_viewport"],
        caption="Too small to tap with a finger: people will press the wrong thing."),
    "link-name": dict(
        key="noname", rank=6, codes=[],
        caption="This link has no words, so phones that read pages aloud can't explain it."),
    "button-name": dict(
        key="noname", rank=6, codes=[],
        caption="This button has no words, so phones that read pages aloud can't explain it."),
    "image-size-responsive": dict(
        key="blurry", rank=5, codes=["legacy_images"],
        caption="This picture looks blurry on phone screens."),
}

# Boxes this big are the page itself, not a problem you can point at.
MAX_BOX_SHARE = 0.45


@dataclass
class Evidence:
    ok: bool = False
    error: str = ""
    image: bytes = b""
    mime: str = ""
    width: int = 0
    height: int = 0
    marks: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    metrics: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------

def fetch_lighthouse(url: str, *, api_key: str = "", strategy: str = "mobile") -> dict:
    """Run PageSpeed on the URL and return its raw JSON. Raises on failure."""
    params = {
        "url": url,
        "strategy": strategy,
        "category": ["performance", "accessibility", "best-practices", "seo"],
    }
    if api_key:
        params["key"] = api_key
    resp = requests.get(ENDPOINT, params=params, timeout=TIMEOUT)
    if resp.status_code != 200:
        reason = ""
        try:
            err = resp.json().get("error") or {}
            reason = (err.get("status") or "") + " " + ((err.get("errors") or [{}])[0].get("reason") or "")
        except Exception:
            pass
        raise RuntimeError(f"PageSpeed returned {resp.status_code} {reason.strip()}".strip())
    return resp.json()


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def _decode_image(data_uri: str):
    if not data_uri or not data_uri.startswith("data:image/") or ";base64," not in data_uri:
        return b"", ""
    head, b64 = data_uri.split(";base64,", 1)
    mime = head[len("data:"):]
    if mime not in ("image/webp", "image/jpeg", "image/png"):
        return b"", ""
    try:
        raw = base64.b64decode(b64, validate=False)
    except (binascii.Error, ValueError):
        return b"", ""
    return raw, mime


def _image_size(raw: bytes, mime: str):
    """Width and height in pixels from the image header, or (0, 0)."""
    try:
        if mime == "image/jpeg":
            i = 2
            while i < len(raw) - 9:
                if raw[i] != 0xFF:
                    i += 1
                    continue
                marker = raw[i + 1]
                if marker in (0xC0, 0xC1, 0xC2):
                    h = int.from_bytes(raw[i + 5:i + 7], "big")
                    w = int.from_bytes(raw[i + 7:i + 9], "big")
                    return w, h
                i += 2 + int.from_bytes(raw[i + 2:i + 4], "big")
        if mime == "image/png" and raw[12:16] == b"IHDR":
            return int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big")
        if mime == "image/webp" and raw[12:16] == b"VP8X":
            return (int.from_bytes(raw[24:27], "little") + 1,
                    int.from_bytes(raw[27:30], "little") + 1)
    except Exception:
        pass
    return 0, 0


def _screenshot(lhr: dict):
    """The full-page screenshot, or Google's last-frame phone screenshot when
    the full page isn't there. Returns (bytes, mime, css_width, css_height)
    where width/height are in the same units as element positions."""
    shot = (lhr.get("fullPageScreenshot") or {}).get("screenshot") or {}
    image, mime = _decode_image(shot.get("data", ""))
    width, height = int(shot.get("width") or 0), int(shot.get("height") or 0)
    if image and width and height:
        return image, mime, width, height

    final = ((lhr.get("audits") or {}).get("final-screenshot") or {}).get("details") or {}
    image, mime = _decode_image(final.get("data", ""))
    if not image:
        return b"", "", 0, 0
    px_w, px_h = _image_size(image, mime)
    screen = (lhr.get("configSettings") or {}).get("screenEmulation") or {}
    css_w = int(screen.get("width") or 412)
    if not (px_w and px_h):
        css_h = int(screen.get("height") or 823)
    else:
        css_h = round(px_h * css_w / px_w)
    return image, mime, css_w, css_h


def _nodes_in(details, out):
    """Every element (with its position) that a check's details point at,
    together with the item it came from, so we can read per-item numbers."""
    if isinstance(details, dict):
        items = details.get("items")
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                if item.get("type") in ("table", "list", "opportunity"):
                    _nodes_in(item, out)
                    continue
                for value in item.values():
                    if isinstance(value, dict) and value.get("type") == "node":
                        out.append((value, item))
                        break
                sub = item.get("subItems")
                if isinstance(sub, dict):
                    _nodes_in(sub, out)
    return out


def _seconds(ms) -> str:
    s = (ms or 0) / 1000
    return f"{s:.1f}".rstrip("0").rstrip(".") + " seconds"


def _kb(n) -> str:
    n = int(n or 0)
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB"
    return f"{max(1, round(n / 1024))} KB"


def extract(psi: dict) -> Evidence:
    """Turn a PageSpeed response into a photo with marks. Never raises."""
    ev = Evidence()
    lhr = (psi or {}).get("lighthouseResult") or {}
    if not lhr:
        ev.error = "PageSpeed sent no Lighthouse result"
        return ev
    runtime = (lhr.get("runtimeError") or {}).get("code")
    if runtime and runtime != "NO_ERROR":
        ev.error = f"Google could not load the page ({runtime})"[:200]
        return ev

    image, mime, width, height = _screenshot(lhr)
    if not image or not width or not height:
        ev.error = "PageSpeed sent no screenshot (keys: %s)" % ",".join(sorted(lhr)[:12])
        ev.error = ev.error[:200]
        return ev
    if len(image) > MAX_IMAGE_BYTES:
        ev.error = f"Screenshot too large ({len(image) // 1024} KB)"
        return ev

    audits = lhr.get("audits") or {}
    lcp_ms = (audits.get("largest-contentful-paint") or {}).get("numericValue")
    total_bytes = (audits.get("total-byte-weight") or {}).get("numericValue")

    # --- marks: group findings by element -----------------------------------
    by_el: dict[str, dict] = {}
    for audit_id, rule in CHECKS.items():
        audit = audits.get(audit_id) or {}
        score = audit.get("score")
        # A check that passed (or doesn't apply) is not a problem to show,
        # except the LCP element, which is informational: show it only when slow.
        if audit_id == "largest-contentful-paint-element":
            if not lcp_ms or lcp_ms < 2500:
                continue
        elif score is None or score >= 0.9:
            continue

        for node, item in _nodes_in(audit.get("details"), []):
            if rule["key"] == "heavy_img" and (item.get("wastedBytes") or 0) < MIN_WASTED_BYTES:
                continue
            rect = node.get("boundingRect") or {}
            w, h = rect.get("width") or 0, rect.get("height") or 0
            left, top = rect.get("left") or 0, rect.get("top") or 0
            if w < 4 or h < 4 or top >= height or left >= width:
                continue
            if (w * h) / float(width * height) > MAX_BOX_SHARE:
                continue
            # Clamp into the picture.
            w = min(w, width - max(left, 0))
            h = min(h, height - max(top, 0))
            left, top = max(left, 0), max(top, 0)

            # The same element can come back under different lhIds from
            # different checks ("page-1-IMG", "1-2-IMG"), so key it by its
            # place on the page instead.
            el_key = f"{round(left)},{round(top)},{round(w)},{round(h)}"
            mark = by_el.setdefault(el_key, {
                "box": [left, top, w, h], "rank": rule["rank"],
                "captions": {}, "codes": set(), "label": node.get("nodeLabel", "")[:80],
            })
            mark["rank"] = min(mark["rank"], rule["rank"])
            mark["codes"].update(rule["codes"])

            if rule["key"] not in mark["captions"]:
                text = rule["caption"]
                if "{kb}" in text:
                    wasted = item.get("wastedBytes")
                    text = text.replace("{kb}", f": shrinking it saves {_kb(wasted)}" if wasted else "")
                if "{lcp}" in text:
                    text = text.replace("{lcp}", f": about {_seconds(lcp_ms)}" if lcp_ms else "")
                mark["captions"][rule["key"]] = (rule["rank"], text)

    marks, per_kind = [], {}
    for m in sorted(by_el.values(), key=lambda m: (m["rank"], m["box"][1])):
        keep = {k: v for k, v in m["captions"].items() if per_kind.get(k, 0) < MAX_PER_KIND}
        if not keep:
            continue
        for k in keep:
            per_kind[k] = per_kind.get(k, 0) + 1
        m["captions"] = keep
        marks.append(m)
        if len(marks) >= MAX_MARKS:
            break
    for n, m in enumerate(marks, start=1):
        x, y, w, h = m["box"]
        ev.marks.append({
            "n": n,
            # Percentages of the picture, so the page can scale it freely.
            "x": round(100 * x / width, 2), "y": round(100 * y / height, 3),
            "w": round(100 * w / width, 2), "h": round(100 * h / height, 3),
            "captions": [t for _, t in sorted(m["captions"].values())],
            "codes": sorted(m["codes"]),
        })

    # --- notes: problems of the whole page ---------------------------------
    viewport = audits.get("viewport") or {}
    if viewport.get("score") is not None and viewport["score"] < 0.9:
        ev.notes.append({
            "key": "not_mobile",
            "text": "The page isn't made for phones: visitors have to pinch and zoom to read it.",
            "codes": ["no_viewport", "fixed_viewport", "fixed_pixel_layout"],
        })
    if lcp_ms and lcp_ms >= 2500:
        ev.notes.append({
            "key": "slow",
            "text": f"On a normal phone the main part of the page takes about {_seconds(lcp_ms)} to appear.",
            "codes": ["slow_html", "heavy_html", "render_blocking"],
        })
    if total_bytes and total_bytes >= 2.5 * 1024 * 1024:
        ev.notes.append({
            "key": "data",
            "text": f"Opening this page once uses {_kb(total_bytes)} of the visitor's data bundle.",
            "codes": ["heavy_html", "legacy_images"],
        })

    def _cat(key):
        c = (lhr.get("categories") or {}).get(key) or {}
        return round(c["score"] * 100) if c.get("score") is not None else None

    ev.metrics = {
        "lcp_ms": round(lcp_ms) if lcp_ms else None,
        "total_bytes": round(total_bytes) if total_bytes else None,
        "performance": _cat("performance"),
        "accessibility": _cat("accessibility"),
        "best_practices": _cat("best-practices"),
        "seo": _cat("seo"),
        "lighthouse": lhr.get("lighthouseVersion", ""),
    }
    ev.image, ev.mime, ev.width, ev.height = image, mime, width, height
    ev.ok = True
    return ev


def capture(url: str, *, api_key: str = "") -> Evidence:
    """Fetch and extract. Never raises."""
    try:
        data = fetch_lighthouse(url, api_key=api_key)
    except requests.Timeout:
        return Evidence(error="Google took too long to load the page")
    except Exception as exc:
        logger.warning("PageSpeed evidence failed for %s: %s", url, exc)
        return Evidence(error=str(exc)[:200] or "Google could not check the page right now")
    return extract(data)
