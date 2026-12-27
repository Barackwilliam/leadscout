"""
The free scoring engine.

Every check here runs on HTML you already downloaded. No API keys, no per-call
cost, no rate limits. This is deliberate: the public scanner has to stay free to
run at any volume, so PageSpeed and the LLM are treated as optional extras that
only fire on demand.

Each check returns Finding objects. A finding knows which score bucket it hurts,
how much it hurts, and how to explain itself to a business owner who has never
heard the word "viewport".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, asdict
from datetime import date
from typing import List

from bs4 import BeautifulSoup

# Score buckets. Keep these stable - the API and dashboard depend on the keys.
DESIGN = "design"
MOBILE = "mobile"
SPEED = "speed"
SEO = "seo"
TRUST = "trust"

BUCKETS = [DESIGN, MOBILE, SPEED, SEO, TRUST]

CRITICAL, MAJOR, MINOR = "critical", "major", "minor"


@dataclass
class Finding:
    code: str            # stable machine key, e.g. "no_viewport"
    bucket: str          # which score it hits
    severity: str
    penalty: int         # points knocked off that bucket, 0-100 scale
    title: str           # plain language, shown to the business owner
    detail: str = ""     # the specific evidence found on their site
    fix: str = ""        # what you would actually do about it

    def as_dict(self):
        return asdict(self)


# --------------------------------------------------------------------------
# Signals of an abandoned site. These are the money checks - a site with a
# 2016 copyright and an expired cert has an owner who knows it's broken.
# --------------------------------------------------------------------------

COPYRIGHT_RE = re.compile(r"(?:©|&copy;|copyright)\s*(?:\d{4}\s*[-–]\s*)?(\d{4})", re.I)
DEAD_TECH = {
    "flash":       (r"<embed[^>]+type=[\"']application/x-shockwave-flash|\.swf\b", "Adobe Flash", CRITICAL),
    "marquee":     (r"<marquee\b", "scrolling <marquee> text", MAJOR),
    "font_tag":    (r"<font\b", "deprecated <font> tags", MAJOR),
    "center_tag":  (r"<center\b", "deprecated <center> tags", MINOR),
    "frameset":    (r"<frameset\b|<frame\b", "HTML frames", CRITICAL),
    "old_jquery":  (r"jquery[.-](?:1\.[0-9]|2\.[0-2])[.\d]*(?:\.min)?\.js", "a jQuery version from the 2010s", MAJOR),
    "bootstrap3":  (r"bootstrap[/.-]3\.[\d.]+", "Bootstrap 3", MINOR),
}

BUILDER_SIGNATURES = {
    "wix":            r"wix\.com|_wixCIDX|wixstatic",
    "godaddy":        r"godaddysites\.com|gd-website-builder",
    "weebly":         r"weebly\.com|weeblysite",
    "wordpress":      r"wp-content|wp-includes",
    "squarespace":    r"squarespace\.com|static1\.squarespace",
    "blogspot":       r"blogspot\.com|blogger\.com",
}


def _text_of(soup: BeautifulSoup) -> str:
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    return soup.get_text(" ", strip=True)


def run_all(fetch_result) -> List[Finding]:
    """Run every free check. Returns a flat list of findings."""
    html = fetch_result.html
    soup = BeautifulSoup(html, "html.parser")
    findings: List[Finding] = []

    findings += _check_transport(fetch_result)
    findings += _check_mobile(soup, html)
    findings += _check_seo(soup, html, fetch_result)
    findings += _check_speed(soup, html, fetch_result)
    findings += _check_design_age(soup, html)
    findings += _check_contactability(soup, html)

    return findings


# --------------------------------------------------------------------------

def _check_transport(fr) -> List[Finding]:
    out = []
    if not fr.is_https:
        out.append(Finding(
            code="no_https", bucket=TRUST, severity=CRITICAL, penalty=40,
            title="The site isn't secure",
            detail="Browsers show a 'Not secure' warning to every visitor.",
            fix="Install an SSL certificate. Free via Let's Encrypt or Cloudflare.",
        ))
    elif not fr.ssl_valid:
        out.append(Finding(
            code="bad_ssl", bucket=TRUST, severity=CRITICAL, penalty=35,
            title="The security certificate is broken or expired",
            detail="Visitors get a full-page warning before they can continue.",
            fix="Renew the certificate and turn on auto-renewal.",
        ))

    if fr.status_code >= 400:
        out.append(Finding(
            code="bad_status", bucket=TRUST, severity=CRITICAL, penalty=50,
            title=f"The homepage returns an error ({fr.status_code})",
            detail="The page isn't loading properly for visitors.",
            fix="Check hosting and DNS.",
        ))
    return out


def _check_mobile(soup, html) -> List[Finding]:
    out = []
    viewport = soup.find("meta", attrs={"name": re.compile("^viewport$", re.I)})
    # Google's "separate mobile URLs" pattern: the desktop page points phones to
    # their own site (YouTube sends them to m.youtube.com). That is built for
    # phones, just not on this page (William, Dec 27: youtube.com scan).
    mobile_twin = soup.find("link", rel=lambda r: r and "alternate" in r,
                            media=re.compile(r"max-width", re.I))

    if not viewport and not mobile_twin:
        out.append(Finding(
            code="no_viewport", bucket=MOBILE, severity=CRITICAL, penalty=55,
            title="The site isn't built for phones",
            detail="There's no mobile viewport setting, so phones shrink the whole "
                   "desktop page down. Visitors have to pinch and zoom to read anything.",
            fix="Add a responsive viewport and rebuild the layout mobile-first.",
        ))
    elif viewport:
        content = (viewport.get("content") or "").lower()
        if "user-scalable=no" in content or "maximum-scale=1" in content:
            out.append(Finding(
                code="zoom_blocked", bucket=MOBILE, severity=MINOR, penalty=8,
                title="Visitors can't zoom in on their phone",
                detail="Pinch-to-zoom is disabled, which is an accessibility problem.",
                fix="Remove the zoom restriction.",
            ))
        if "width=device-width" not in content:
            out.append(Finding(
                code="fixed_viewport", bucket=MOBILE, severity=MAJOR, penalty=30,
                title="The mobile layout is locked to a fixed width",
                fix="Set the viewport to device width.",
            ))

    # Fixed pixel widths in inline styles - a reliable tell for a 2010s layout.
    fixed_widths = re.findall(r"width\s*:\s*(\d{3,4})px", html, re.I)
    wide = [w for w in fixed_widths if int(w) >= 900]
    if len(wide) >= 3:
        out.append(Finding(
            code="fixed_pixel_layout", bucket=MOBILE, severity=MAJOR, penalty=25,
            title="The layout uses fixed widths that overflow on phones",
            detail=f"Found {len(wide)} elements hard-coded wider than 900px.",
            fix="Convert the layout to a fluid responsive grid.",
        ))

    if not re.search(r"@media\b", html, re.I) and not soup.find("link", attrs={"media": True}):
        out.append(Finding(
            code="no_media_queries", bucket=MOBILE, severity=MAJOR, penalty=20,
            title="No responsive rules found in the page",
            detail="The layout doesn't appear to adapt to different screen sizes.",
            fix="Add responsive breakpoints, or rebuild on a modern framework.",
        ))

    # Table-based layout: tables nested 2+ deep is almost always layout, not data.
    tables = soup.find_all("table")
    nested = [t for t in tables if t.find_parent("table")]
    if nested:
        out.append(Finding(
            code="table_layout", bucket=MOBILE, severity=CRITICAL, penalty=35,
            title="The page is built with nested tables",
            detail="This is a layout technique from the early 2000s. It never works on mobile.",
            fix="Rebuild the layout with modern CSS.",
        ))
    return out


def _check_seo(soup, html, fr) -> List[Finding]:
    out = []

    title = soup.find("title")
    title_text = title.get_text(strip=True) if title else ""
    if not title_text:
        out.append(Finding(
            code="no_title", bucket=SEO, severity=CRITICAL, penalty=30,
            title="The page has no title",
            detail="Google has nothing to show as the headline in search results.",
            fix="Write a title with the business name and what it does.",
        ))
    elif len(title_text) < 15:
        out.append(Finding(
            code="thin_title", bucket=SEO, severity=MAJOR, penalty=15,
            title="The page title is too short to rank",
            detail=f"Current title: \"{title_text}\"",
            fix="Expand it to include the service and the city.",
        ))
    elif re.match(r"^(home|untitled|index|welcome|new page|my site)\b", title_text, re.I):
        out.append(Finding(
            code="placeholder_title", bucket=SEO, severity=MAJOR, penalty=20,
            title="The page title is still a placeholder",
            detail=f"Current title: \"{title_text}\"",
            fix="Replace with the business name and main service.",
        ))

    desc = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    if not desc or not (desc.get("content") or "").strip():
        out.append(Finding(
            code="no_meta_description", bucket=SEO, severity=MAJOR, penalty=18,
            title="No description for search results",
            detail="Google is guessing what text to show under the link.",
            fix="Write a 150-character description for each page.",
        ))

    h1s = soup.find_all("h1")
    if not h1s:
        out.append(Finding(
            code="no_h1", bucket=SEO, severity=MAJOR, penalty=15,
            title="The page has no main heading",
            fix="Add one clear H1 that states what the business does.",
        ))
    elif len(h1s) > 3:
        out.append(Finding(
            code="many_h1", bucket=SEO, severity=MINOR, penalty=6,
            title=f"The page has {len(h1s)} competing main headings",
            fix="Keep one H1 and demote the rest.",
        ))

    if not soup.find("script", attrs={"type": "application/ld+json"}):
        out.append(Finding(
            code="no_schema", bucket=SEO, severity=MINOR, penalty=10,
            title="No structured data for Google",
            detail="Business hours, address and reviews can't show in search results.",
            fix="Add LocalBusiness structured data.",
        ))

    if not soup.find("meta", attrs={"property": "og:title"}):
        out.append(Finding(
            code="no_open_graph", bucket=SEO, severity=MINOR, penalty=8,
            title="Links look broken when shared on WhatsApp or Facebook",
            detail="No preview image or title is set, so shared links show as bare text.",
            fix="Add Open Graph tags with a preview image.",
        ))

    text = _text_of(BeautifulSoup(html, "html.parser"))
    words = len(text.split())
    if words < 120:
        out.append(Finding(
            code="thin_content", bucket=SEO, severity=MAJOR, penalty=20,
            title="There's almost no text on the page",
            detail=f"Only about {words} words. Google has nothing to rank.",
            fix="Write real service descriptions and location content.",
        ))

    if re.search(r"lorem ipsum|dolor sit amet", html, re.I):
        out.append(Finding(
            code="lorem_ipsum", bucket=SEO, severity=CRITICAL, penalty=25,
            title="Placeholder text was never replaced",
            detail="'Lorem ipsum' filler text is still live on the page.",
            fix="Replace with real copy.",
        ))
    return out


def _speed_penalty(elapsed_ms: int) -> int:
    """Smooth curve instead of hard steps.

    A stepped penalty means 1.9s and 2.1s differ by 12 points, so the same site
    scores differently depending on whether the host happened to be warm. That
    variance destroys trust in the number - an owner who scans twice and sees
    82 then 87 stops believing either. Interpolating removes the cliff.
    """
    points = [(800, 0), (1500, 6), (2500, 18), (4000, 30), (7000, 42)]
    if elapsed_ms <= points[0][0]:
        return 0
    if elapsed_ms >= points[-1][0]:
        return points[-1][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if elapsed_ms <= x1:
            span = x1 - x0
            return round(y0 + (y1 - y0) * (elapsed_ms - x0) / span)
    return points[-1][1]


def _check_speed(soup, html, fr) -> List[Finding]:
    """Cheap proxies for performance. Not a substitute for PageSpeed, but free
    and good enough to rank leads before spending an API call."""
    out = []

    pen = _speed_penalty(fr.elapsed_ms)
    if pen >= 28:
        sev = CRITICAL
    elif pen >= 12:
        sev = MAJOR
    elif pen > 0:
        sev = MINOR
    else:
        sev = None

    if sev:
        out.append(Finding(
            code="slow_html", bucket=SPEED, severity=sev, penalty=pen,
            title="The page is slow to respond",
            detail=f"The HTML alone took {fr.elapsed_ms/1000:.1f} seconds to arrive.",
            fix="Move to faster hosting and add caching.",
        ))

    kb = fr.bytes_downloaded / 1024
    if kb > 500:
        out.append(Finding(
            code="heavy_html", bucket=SPEED, severity=MAJOR, penalty=18,
            title="The page code is bloated",
            detail=f"The HTML file alone is {kb:.0f} KB before images load.",
            fix="Strip unused markup and inline styles.",
        ))

    head = soup.find("head")
    blocking = 0
    if head:
        blocking = len([s for s in head.find_all("script")
                        if s.get("src") and not (s.get("async") or s.get("defer"))])
    if blocking >= 5:
        out.append(Finding(
            code="render_blocking", bucket=SPEED, severity=MAJOR, penalty=20,
            title="Too many scripts block the page from showing",
            detail=f"{blocking} scripts load before anything appears on screen.",
            fix="Defer non-critical scripts.",
        ))

    imgs = soup.find_all("img")
    if imgs:
        no_lazy = [i for i in imgs if not i.get("loading")]
        if len(imgs) >= 8 and len(no_lazy) / len(imgs) > 0.7:
            out.append(Finding(
                code="no_lazy_loading", bucket=SPEED, severity=MINOR, penalty=12,
                title="All images load at once",
                detail=f"{len(no_lazy)} of {len(imgs)} images load immediately, "
                       "even the ones far down the page.",
                fix="Add lazy loading below the fold.",
            ))

        legacy = [i for i in imgs
                  if re.search(r"\.(?:bmp|gif|tiff?)(?:\?|$)", i.get("src") or "", re.I)]
        if legacy:
            out.append(Finding(
                code="legacy_images", bucket=SPEED, severity=MINOR, penalty=8,
                title="Images use outdated formats",
                detail=f"{len(legacy)} images are GIF/BMP/TIFF.",
                fix="Convert to WebP.",
            ))
    return out


def _check_design_age(soup, html) -> List[Finding]:
    out = []

    # Stale copyright year - the single best "this site is abandoned" signal.
    years = [int(y) for y in COPYRIGHT_RE.findall(html) if 1995 <= int(y) <= date.today().year + 1]
    if years:
        newest = max(years)
        gap = date.today().year - newest
        if gap >= 4:
            out.append(Finding(
                code="stale_copyright", bucket=DESIGN, severity=MAJOR, penalty=25,
                title=f"The site hasn't been updated since {newest}",
                detail=f"The footer still says {newest}. That's {gap} years ago.",
                fix="A rebuild, not a date change.",
            ))
        elif gap >= 2:
            out.append(Finding(
                code="aging_copyright", bucket=DESIGN, severity=MINOR, penalty=10,
                title=f"The footer copyright says {newest}",
                fix="Update it, and audit whatever else is stale.",
            ))

    for code, (pattern, label, severity) in DEAD_TECH.items():
        if re.search(pattern, html, re.I):
            penalty = {CRITICAL: 30, MAJOR: 18, MINOR: 8}[severity]
            out.append(Finding(
                code=f"dead_tech_{code}", bucket=DESIGN, severity=severity, penalty=penalty,
                title=f"The site still uses {label}",
                detail="Modern browsers handle this badly or not at all.",
                fix="Rebuild the affected sections.",
            ))

    for name, pattern in BUILDER_SIGNATURES.items():
        if re.search(pattern, html, re.I):
            out.append(Finding(
                code=f"builder_{name}", bucket=DESIGN, severity=MINOR, penalty=0,
                title=f"Built on {name.title()}",
                detail="Useful context for the pitch, not a problem by itself.",
                fix="",
            ))
            break

    imgs = soup.find_all("img")
    word_count = len(_text_of(BeautifulSoup(html, "html.parser")).split())

    if imgs:
        no_alt = [i for i in imgs if not (i.get("alt") or "").strip()]
        if len(no_alt) / len(imgs) > 0.6:
            out.append(Finding(
                code="missing_alt", bucket=DESIGN, severity=MINOR, penalty=10,
                title="Images have no descriptions",
                detail=f"{len(no_alt)} of {len(imgs)} images are missing alt text.",
                fix="Add alt text for accessibility and image search.",
            ))
    else:
        out.append(Finding(
            code="no_images", bucket=DESIGN, severity=MAJOR, penalty=22,
            title="The page has no images at all",
            detail="Nothing for a visitor to look at - no photos of the work, "
                   "the team or the premises.",
            fix="Add real photos of the business, staff and completed jobs.",
        ))

    # A page with barely any markup and barely any words isn't "well designed",
    # it's empty. Without this, holding pages score 100 on design.
    structural_tags = len(soup.find_all(
        ["section", "article", "header", "footer", "nav", "main", "div", "h2", "h3"]
    ))
    if word_count < 60 and structural_tags < 8:
        out.append(Finding(
            code="empty_page", bucket=DESIGN, severity=CRITICAL, penalty=45,
            title="There's essentially nothing on the page",
            detail=f"About {word_count} words and almost no page structure. "
                   "Visitors arrive and find nothing.",
            fix="Build a real homepage: services, proof, and a way to get in touch.",
        ))

    # Inline styling everywhere = hand-edited over years, no design system.
    inline = len(re.findall(r"\sstyle\s*=\s*[\"']", html))
    if inline > 40:
        out.append(Finding(
            code="inline_styles", bucket=DESIGN, severity=MINOR, penalty=8,
            title="Styling is scattered through the page code",
            detail=f"{inline} inline style attributes found.",
            fix="Move styling into a stylesheet.",
        ))
    return out


def _check_contactability(soup, html) -> List[Finding]:
    """Can a customer actually reach this business? This is the one that makes
    owners wince, because it's directly costing them money."""
    out = []

    has_tel = bool(soup.find("a", href=re.compile(r"^tel:", re.I)))
    has_mail = bool(soup.find("a", href=re.compile(r"^mailto:", re.I)))
    has_whatsapp = bool(re.search(r"wa\.me/|api\.whatsapp\.com|whatsapp://", html, re.I))
    has_form = bool(soup.find("form"))

    if not any([has_tel, has_mail, has_whatsapp, has_form]):
        out.append(Finding(
            code="no_contact_method", bucket=TRUST, severity=CRITICAL, penalty=35,
            title="There's no way to contact the business",
            detail="No clickable phone number, email link, WhatsApp or contact form.",
            fix="Add a tap-to-call button and a WhatsApp link.",
        ))
    else:
        if not has_tel and re.search(r"\+?\d[\d\s\-()]{7,}\d", _text_of(BeautifulSoup(html, "html.parser"))):
            out.append(Finding(
                code="phone_not_clickable", bucket=MOBILE, severity=MAJOR, penalty=15,
                title="The phone number can't be tapped on mobile",
                detail="The number is written as plain text, so phone users have to "
                       "copy it out by hand.",
                fix="Make it a tap-to-call link.",
            ))
        if not has_whatsapp:
            out.append(Finding(
                code="no_whatsapp", bucket=TRUST, severity=MINOR, penalty=10,
                title="No WhatsApp contact option",
                detail="Most customers here would rather message than call or email.",
                fix="Add a WhatsApp chat button.",
            ))

    if not soup.find("a", href=re.compile(r"facebook\.com|instagram\.com|linkedin\.com|twitter\.com|x\.com|tiktok\.com", re.I)):
        out.append(Finding(
            code="no_social", bucket=TRUST, severity=MINOR, penalty=6,
            title="The site doesn't link to any social accounts",
            fix="Link the active profiles so visitors can check the business is real.",
        ))
    return out
