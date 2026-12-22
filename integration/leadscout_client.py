"""
LeadScout client, to live inside the JamiiTek project.

Copy this file into your jamiitek project (e.g. tools/leadscout_client.py).

Everything goes through the server, never the browser. That means:
  - the API token never reaches client-side JavaScript
  - no CORS configuration needed on LeadScout at all
  - the LeadScout URL stays private, so nobody can hammer it directly
  - you can rate limit and cache on the JamiiTek side too

Add to jamiitek settings.py:

    LEADSCOUT_URL = os.environ.get("LEADSCOUT_URL", "https://leadscout.onrender.com")
    LEADSCOUT_TOKEN = os.environ.get("LEADSCOUT_TOKEN", "")
"""

from __future__ import annotations

import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

# Render free tier sleeps. A cold start can take 50+ seconds, which is longer
# than any sane request timeout, so the first scan after idle will fail unless
# something keeps the service awake. See keep_awake() below.
SCAN_TIMEOUT = 45
API_TIMEOUT = 15


class LeadScoutError(Exception):
    """Raised with a message safe to show a visitor."""


def _base() -> str:
    url = getattr(settings, "LEADSCOUT_URL", "").rstrip("/")
    if not url:
        raise LeadScoutError("The scanner isn't configured yet.")
    return url


def _headers() -> dict:
    token = getattr(settings, "LEADSCOUT_TOKEN", "")
    if not token:
        raise LeadScoutError("The scanner isn't configured yet.")
    return {"Authorization": f"Token {token}"}


# --------------------------------------------------------------------------
# Public scan - no token needed, this is the endpoint visitors trigger
# --------------------------------------------------------------------------

def scan(url: str, email: str = "") -> dict:
    payload = {"url": url}
    if email:
        payload["email"] = email

    try:
        resp = requests.post(
            f"{_base()}/api/scan/", json=payload, timeout=SCAN_TIMEOUT
        )
    except requests.Timeout:
        raise LeadScoutError(
            "The check is taking longer than usual. Give it a moment and try again."
        )
    except requests.RequestException:
        logger.exception("LeadScout unreachable")
        raise LeadScoutError("The checker is offline right now. Try again shortly.")

    try:
        data = resp.json()
    except ValueError:
        raise LeadScoutError("The checker returned something unexpected.")

    if resp.status_code == 429:
        raise LeadScoutError("That's a lot of checks. Try again in an hour.")
    if resp.status_code >= 400:
        # LeadScout's own errors are already written for a business owner,
        # so pass them straight through rather than replacing them.
        raise LeadScoutError(data.get("error") or "That check didn't go through.")

    return data


# --------------------------------------------------------------------------
# Internal API - token required, never call these from a public view
# --------------------------------------------------------------------------

def leads(**filters) -> dict:
    """filters: status, city, industry, min_opportunity, q, page"""
    resp = requests.get(
        f"{_base()}/api/leads/", headers=_headers(),
        params={k: v for k, v in filters.items() if v not in (None, "")},
        timeout=API_TIMEOUT,
    )
    resp.raise_for_status()
    return resp.json()


def lead(lead_id: str) -> dict:
    resp = requests.get(
        f"{_base()}/api/leads/{lead_id}/", headers=_headers(), timeout=API_TIMEOUT
    )
    resp.raise_for_status()
    return resp.json()


def stats() -> dict:
    resp = requests.get(
        f"{_base()}/api/leads/stats/", headers=_headers(), timeout=API_TIMEOUT
    )
    resp.raise_for_status()
    return resp.json()


def rescan(lead_id: str, depth: str = "standard") -> dict:
    resp = requests.post(
        f"{_base()}/api/leads/{lead_id}/rescan/", headers=_headers(),
        json={"depth": depth}, timeout=90,
    )
    resp.raise_for_status()
    return resp.json()


def keep_awake() -> bool:
    """Ping LeadScout so Render doesn't spin it down.

    Call this from a cron job every 10 minutes. Without it, the first visitor
    after a quiet period waits nearly a minute and assumes the tool is broken.
    """
    try:
        resp = requests.get(f"{_base()}/", timeout=20)
        return resp.status_code == 200
    except requests.RequestException:
        return False
