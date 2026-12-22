"""
Google PageSpeed Insights.

Free, no billing, no card. But it is slow (20-40s per call) and rate limited,
so it never runs inside a web request. It's a deep-pass enrichment that runs
from a queue or a management command, only on leads that already look promising
from the free heuristics.

Without an API key you get roughly 25 requests/day. A free key raises that a lot
and still costs nothing - get one at console.cloud.google.com.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

import requests

logger = logging.getLogger(__name__)

ENDPOINT = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
TIMEOUT = 75


@dataclass
class PageSpeedResult:
    strategy: str
    performance: Optional[int] = None
    accessibility: Optional[int] = None
    best_practices: Optional[int] = None
    seo: Optional[int] = None
    lcp_ms: Optional[int] = None
    cls: Optional[float] = None
    tbt_ms: Optional[int] = None
    total_bytes: Optional[int] = None
    ok: bool = False
    error: str = ""
    opportunities: list = field(default_factory=list)


def _cat(data, key):
    cat = data.get("lighthouseResult", {}).get("categories", {}).get(key)
    if cat and cat.get("score") is not None:
        return round(cat["score"] * 100)
    return None


def _audit_ms(audits, key):
    a = audits.get(key, {})
    v = a.get("numericValue")
    return round(v) if v is not None else None


def run(url: str, *, api_key: str = "", strategy: str = "mobile") -> PageSpeedResult:
    result = PageSpeedResult(strategy=strategy)
    params = {
        "url": url,
        "strategy": strategy,
        "category": ["performance", "accessibility", "best-practices", "seo"],
    }
    if api_key:
        params["key"] = api_key

    try:
        resp = requests.get(ENDPOINT, params=params, timeout=TIMEOUT)
    except requests.RequestException as exc:
        result.error = f"PageSpeed request failed: {exc.__class__.__name__}"
        return result

    if resp.status_code != 200:
        result.error = f"PageSpeed returned {resp.status_code}"
        return result

    try:
        data = resp.json()
    except ValueError:
        result.error = "PageSpeed returned unreadable data"
        return result

    audits = data.get("lighthouseResult", {}).get("audits", {})

    result.performance = _cat(data, "performance")
    result.accessibility = _cat(data, "accessibility")
    result.best_practices = _cat(data, "best-practices")
    result.seo = _cat(data, "seo")
    result.lcp_ms = _audit_ms(audits, "largest-contentful-paint")
    result.tbt_ms = _audit_ms(audits, "total-blocking-time")
    result.total_bytes = _audit_ms(audits, "total-byte-weight")

    cls_val = audits.get("cumulative-layout-shift", {}).get("numericValue")
    result.cls = round(cls_val, 3) if cls_val is not None else None

    # The savings opportunities are genuinely useful pitch material.
    for key, audit in audits.items():
        details = audit.get("details") or {}
        savings = details.get("overallSavingsMs")
        if savings and savings > 500:
            result.opportunities.append({
                "id": key,
                "title": audit.get("title", ""),
                "savings_ms": round(savings),
            })
    result.opportunities.sort(key=lambda o: -o["savings_ms"])
    result.opportunities = result.opportunities[:5]

    result.ok = True
    return result
