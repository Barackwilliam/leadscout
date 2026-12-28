"""
The orchestrator.

Three depths, because they have very different costs:

  QUICK   fetch + heuristics + score.        ~2s,  free.      Public scanner.
  STANDARD  + AI summary.                    ~5s,  ~free.     After email capture.
  DEEP      + PageSpeed + AI outreach draft. ~60s, free-ish.  Queued, hot leads only.

Never run DEEP inside a web request. It will time out on Render's free tier.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import List, Optional

from bs4 import BeautifulSoup

from . import ai_notes, heuristics, pagespeed, photos, readability
from .fetcher import BROWSER_USER_AGENT, FetchError, fetch
from .scorer import ScoreCard, score

logger = logging.getLogger(__name__)

QUICK, STANDARD, DEEP = "quick", "standard", "deep"


@dataclass
class AuditReport:
    url: str = ""
    requested_url: str = ""
    ok: bool = False
    error: str = ""
    depth: str = QUICK

    scorecard: Optional[ScoreCard] = None
    findings: List[heuristics.Finding] = field(default_factory=list)

    page_title: str = ""
    business_guess: dict = field(default_factory=dict)
    summary: str = ""
    outreach_draft: str = ""
    pagespeed_mobile: Optional[pagespeed.PageSpeedResult] = None

    fetch_ms: int = 0
    total_ms: int = 0
    # A cookie wall or robot check stood in front of the page ("cookie"/"robot").
    blocked: str = ""
    # The page is drawn by JavaScript, so only head-level checks were counted.
    limited: bool = False
    # The business's own photos found on the page (engine/photos.py).
    photos: List[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "url": self.url,
            "requested_url": self.requested_url,
            "ok": self.ok,
            "error": self.error,
            "depth": self.depth,
            "page_title": self.page_title,
            "overall": self.scorecard.overall if self.scorecard else None,
            "grade": self.scorecard.grade if self.scorecard else "",
            "headline": self.scorecard.headline if self.scorecard else "",
            "scores": self.scorecard.scores if self.scorecard else {},
            "opportunity": self.scorecard.opportunity if self.scorecard else None,
            "opportunity_label": self.scorecard.opportunity_label if self.scorecard else "",
            "critical_count": self.scorecard.critical_count if self.scorecard else 0,
            "findings": [f.as_dict() for f in self.findings],
            "summary": self.summary,
            "business_guess": self.business_guess,
            "fetch_ms": self.fetch_ms,
            "total_ms": self.total_ms,
            "blocked": self.blocked,
            "limited": self.limited,
        }


BLOCKED_ERRORS = {
    "cookie": "This site showed us a cookie consent page instead of the site itself, "
              "so we can't give it a fair score.",
    "robot": "This site only lets real browsers in (it showed a robot check), "
             "so we can't give it a fair score.",
}
LIMITED_HEADLINE = ("This site draws its pages with JavaScript, so this check covers "
                    "only what loads first: security, Google basics and speed.")


def run(url: str, *, depth: str = QUICK, business_name: str = "",
        psi_key: str = "", sender: str = "") -> AuditReport:
    import time
    started = time.perf_counter()
    report = AuditReport(requested_url=url, depth=depth)

    try:
        fr = fetch(url)
    except FetchError as exc:
        report.error = str(exc)
        report.total_ms = int((time.perf_counter() - started) * 1000)
        return report

    # Big sites hand robots an empty shell or a cookie wall. Look once more as
    # a phone browser before judging anything (William, Dec 27: youtube.com 59).
    if readability.blocked_reason(fr) or readability.js_built(fr):
        try:
            second = fetch(url, user_agent=BROWSER_USER_AGENT)
        except FetchError:
            second = None
        if readability.richer(fr, second):
            fr = second

    report.url = fr.url
    report.fetch_ms = fr.elapsed_ms

    blocked = readability.blocked_reason(fr)
    if blocked:
        report.blocked = blocked
        report.error = BLOCKED_ERRORS[blocked]
        report.total_ms = int((time.perf_counter() - started) * 1000)
        return report

    findings = heuristics.run_all(fr)
    if readability.js_built(fr):
        report.limited = True
        findings = [f for f in findings if f.code not in readability.CONTENT_CODES]
    card = score(findings)
    if report.limited:
        card.headline = LIMITED_HEADLINE

    report.findings = findings
    report.scorecard = card
    report.ok = True

    soup = BeautifulSoup(fr.html, "html.parser")
    title = soup.find("title")
    report.page_title = title.get_text(strip=True)[:200] if title else ""
    try:
        report.photos = photos.find_photos(soup, fr.url)
    except Exception:
        logger.exception("Photo search failed - continuing without photos.")

    if depth in (STANDARD, DEEP):
        try:
            report.summary = ai_notes.write_summary(
                card, findings, business_name=business_name or report.page_title
            )
        except Exception:
            logger.exception("Summary generation failed - continuing without it.")

    if depth == DEEP:
        try:
            text = heuristics._text_of(BeautifulSoup(fr.html, "html.parser"))[:4000]
            report.business_guess = ai_notes.classify_business(text) or {}
        except Exception:
            logger.exception("Business classification failed.")

        try:
            report.pagespeed_mobile = pagespeed.run(fr.url, api_key=psi_key, strategy="mobile")
        except Exception:
            logger.exception("PageSpeed failed - heuristic speed score still stands.")

        try:
            name = (report.business_guess.get("business_name")
                    or business_name or report.page_title)
            report.outreach_draft = ai_notes.write_outreach(
                card, findings, business_name=name, sender=sender, channel="whatsapp"
            )
        except Exception:
            logger.exception("Outreach draft failed.")

    report.total_ms = int((time.perf_counter() - started) * 1000)
    return report
