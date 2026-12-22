"""
Turns a pile of findings into numbers you can sort a lead list by.

Two separate outputs, and the distinction matters:

  * SCORES - how bad the site is. Shown to the business owner.
  * OPPORTUNITY - how good a lead this is for you. Never shown to them.

They are not the same thing. A site scoring 12/100 sounds like a great lead, but
if it's a dead business with no phone number and no social presence, it's a
waste of an outreach. The opportunity grade weighs "clearly broken" against
"clearly alive and spending money".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List

from .heuristics import BUCKETS, CRITICAL, MAJOR, Finding

# How much each bucket contributes to the headline score.
BUCKET_WEIGHTS = {
    "design": 0.22,
    "mobile": 0.28,   # weighted highest: almost all traffic here is mobile
    "speed":  0.20,
    "seo":    0.18,
    "trust":  0.12,
}

# Findings that prove the business is still active and worth pitching.
ALIVE_SIGNALS = {"no_whatsapp", "no_social", "phone_not_clickable"}
DEAD_SIGNALS = {"bad_status", "thin_content", "no_contact_method"}


@dataclass
class ScoreCard:
    scores: Dict[str, int] = field(default_factory=dict)
    overall: int = 0
    grade: str = ""
    opportunity: int = 0
    opportunity_label: str = ""
    critical_count: int = 0
    major_count: int = 0
    headline: str = ""
    top_issues: List[dict] = field(default_factory=list)


def _bucket_score(findings: List[Finding], bucket: str) -> int:
    """Start at 100, subtract penalties, with diminishing returns so that a site
    with eight problems doesn't score identically to one with fifteen."""
    penalties = sorted(
        (f.penalty for f in findings if f.bucket == bucket and f.penalty > 0),
        reverse=True,
    )
    score = 100.0
    for i, p in enumerate(penalties):
        # Each successive finding in the same bucket counts a little less.
        score -= p * (0.85 ** i)
    return max(0, min(100, round(score)))


def _grade(overall: int) -> str:
    if overall >= 85:
        return "Healthy"
    if overall >= 70:
        return "Minor issues"
    if overall >= 50:
        return "Needs work"
    if overall >= 30:
        return "Serious problems"
    return "Critical"


def _headline(scorecard_scores: Dict[str, int], findings: List[Finding],
              overall: int) -> str:
    """One sentence you could paste straight into a WhatsApp message."""
    crits = [f for f in findings if f.severity == CRITICAL]
    if crits:
        return crits[0].title

    # A healthy site must not get an alarming headline. Overstating problems on
    # a good site is how the whole tool loses credibility.
    if overall >= 85:
        return "The site is in good shape - only small improvements left"
    if overall >= 70:
        return "The site works, but a few things are costing you visitors"

    worst_bucket = min(scorecard_scores, key=scorecard_scores.get)
    phrasing = {
        "mobile": "The site doesn't work properly on phones",
        "speed":  "The site is slow enough that visitors leave",
        "seo":    "The site is close to invisible on Google",
        "design": "The design is years out of date",
        "trust":  "Visitors have no easy way to get in touch",
    }
    return phrasing.get(worst_bucket, "The site has several issues worth fixing")


def score(findings: List[Finding]) -> ScoreCard:
    scores = {b: _bucket_score(findings, b) for b in BUCKETS}
    overall = round(sum(scores[b] * BUCKET_WEIGHTS[b] for b in BUCKETS))

    crits = sum(1 for f in findings if f.severity == CRITICAL)
    majors = sum(1 for f in findings if f.severity == MAJOR)

    # Opportunity: broken enough to need you, alive enough to pay you.
    codes = {f.code for f in findings}
    brokenness = 100 - overall
    alive = 0

    # A page with almost no content AND no images is usually parked, a holding
    # page, or a business that folded. Broken, but nobody is there to sell to.
    looks_abandoned = "bad_status" in codes or (
        "thin_content" in codes and "no_images" in codes
    )

    if not looks_abandoned:
        alive += 30
    if not {"thin_content", "lorem_ipsum"} <= codes:
        alive += 10                      # real content, someone wrote it
    if any(c.startswith("builder_") for c in codes):
        alive += 8                       # someone once paid for this site
    if "stale_copyright" in codes:
        alive += 8                       # owner already knows it's old
    if {"phone_not_clickable", "no_whatsapp"} & codes:
        alive += 6                       # a real phone number exists on the page

    if "bad_status" in codes:
        alive -= 40                      # can't sell to a 404

    alive = max(0, min(70, alive))

    # Multiplicative, not additive. A site scoring 96/100 is not a lead no matter
    # how alive the business is - there's nothing to sell them. Aliveness only
    # amplifies brokenness, it never creates opportunity on its own.
    opportunity = max(0, min(100, round(brokenness * (0.5 + alive / 100))))

    if opportunity >= 75:
        label = "Hot"
    elif opportunity >= 55:
        label = "Worth a message"
    elif opportunity >= 35:
        label = "Low priority"
    else:
        label = "Skip"

    ranked = sorted(
        [f for f in findings if f.penalty > 0],
        key=lambda f: ({CRITICAL: 0, MAJOR: 1}.get(f.severity, 2), -f.penalty),
    )

    return ScoreCard(
        scores=scores,
        overall=overall,
        grade=_grade(overall),
        opportunity=opportunity,
        opportunity_label=label,
        critical_count=crits,
        major_count=majors,
        headline=_headline(scores, findings, overall),
        top_issues=[f.as_dict() for f in ranked[:6]],
    )
