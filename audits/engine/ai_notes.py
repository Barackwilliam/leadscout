"""
The LLM layer.

Important design decision: the AI does NOT do the scoring. The heuristics do.
The AI only rewrites findings into human language and drafts outreach.

Why that matters:
  * Scoring stays deterministic, free, and identical every time you run it.
  * You can audit 500 sites without a single token spent.
  * The model can't hallucinate a problem the site doesn't have, because it
    only ever sees findings the code already proved.

Groq's free tier is plenty for this. Falls back to a template if it's down -
the system must never break just because an LLM call failed.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Optional

import requests

logger = logging.getLogger(__name__)

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
# llama-3.3-70b-versatile was retired for free Groq accounts in Dec 2026, so
# the default is a model the free tier still serves. If GROQ_MODEL names one
# Groq has retired, _call() retries once with FALLBACK_MODEL.
DEFAULT_MODEL = "openai/gpt-oss-120b"
FALLBACK_MODEL = "openai/gpt-oss-120b"
TIMEOUT = 30


SUMMARY_SYSTEM = """You write short website audit summaries for small business owners.

Rules:
- Write to the owner, not about them. Use "your site".
- Plain language. Never use: viewport, DOM, render-blocking, schema, LCP, meta tag.
  Translate them into what the customer experiences instead.
- Lead with what it costs them in customers, not what's technically wrong.
- 3 short sentences maximum. No greeting, no sign-off, no bullet points.
- Never invent a problem that isn't in the findings list.
- Never mention rebuilding, pricing, or hiring anyone. This is a diagnosis, not a pitch.
"""

OUTREACH_SYSTEM = """You draft first-contact messages from a web developer to a
small business owner whose website has problems.

Rules:
- Sound like one person messaging another, not a marketing agency.
- Open with the single most costly problem, stated concretely.
- No flattery, no "I hope this finds you well", no "I noticed your website and...".
- Never insult the site or the person who built it.
- One clear, low-commitment ask at the end.
- Under 90 words. No subject line unless asked. No emoji.
"""


def _payload(model, messages, temperature, max_tokens) -> dict:
    body = {"model": model, "messages": messages, "temperature": temperature,
            "max_tokens": max_tokens}
    if model.startswith("openai/gpt-oss"):
        # Reasoning models spend tokens thinking before they answer. Keep the
        # thinking short and leave room for the answer itself.
        body["reasoning_effort"] = "low"
        body["max_tokens"] = max_tokens + 700
    return body


def _model_gone(resp) -> bool:
    text = resp.text.lower()
    return resp.status_code in (400, 403, 404) and (
        "decommissioned" in text or "model_not_found" in text
        or "does not exist" in text or "not available" in text)


def _call(messages, *, model=None, api_key=None, temperature=0.4, max_tokens=400,
          timeout=None) -> Optional[str]:
    key = api_key or os.environ.get("GROQ_API_KEY", "")
    if not key:
        logger.info("No GROQ_API_KEY set - skipping AI generation.")
        return None

    chosen = model or os.environ.get("GROQ_MODEL", "") or DEFAULT_MODEL
    tried = []
    while chosen and chosen not in tried:
        tried.append(chosen)
        try:
            resp = requests.post(
                GROQ_URL,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                         "User-Agent": "JamiiTek-LeadScout/1.0"},
                json=_payload(chosen, messages, temperature, max_tokens),
                timeout=timeout or TIMEOUT,
            )
        except requests.RequestException as exc:
            logger.warning("Groq call failed: %s", exc.__class__.__name__)
            return None

        if resp.status_code == 200:
            try:
                content = resp.json()["choices"][0]["message"]["content"]
            except (KeyError, IndexError, ValueError, TypeError):
                logger.warning("Unexpected Groq response shape.")
                return None
            return (content or "").strip() or None

        logger.warning("Groq returned %s for %s: %s", resp.status_code, chosen, resp.text[:200])
        if _model_gone(resp):
            chosen = FALLBACK_MODEL
            continue
        return None
    return None


def _findings_block(scorecard, findings) -> str:
    lines = [f"Overall score: {scorecard.overall}/100 ({scorecard.grade})"]
    for b, s in scorecard.scores.items():
        lines.append(f"  {b}: {s}/100")
    lines.append("Problems found:")
    for f in findings:
        if f.penalty <= 0:
            continue
        lines.append(f"  - [{f.severity}] {f.title}. {f.detail}".rstrip())
    return "\n".join(lines)


def _fallback_summary(scorecard) -> str:
    issues = [i["title"].lower() for i in scorecard.top_issues[:2]]
    joined = " and ".join(issues) if issues else "several issues"
    return (
        f"Your site scores {scorecard.overall} out of 100. "
        f"The main problems: {joined}. "
        "Each one quietly costs you visitors who would otherwise have got in touch."
    )


def write_summary(scorecard, findings, *, business_name: str = "", **kw) -> str:
    """Owner-facing plain-language summary. Shown on the public scan page."""
    name = business_name or "this business"
    user = (
        f"Business: {name}\n\n{_findings_block(scorecard, findings)}\n\n"
        "Write the summary."
    )
    out = _call(
        [{"role": "system", "content": SUMMARY_SYSTEM},
         {"role": "user", "content": user}],
        temperature=0.3, max_tokens=200, **kw
    )
    return out or _fallback_summary(scorecard)


def write_outreach(scorecard, findings, *, business_name: str = "",
                   owner_name: str = "", channel: str = "whatsapp",
                   sender: str = "", preview_url: str = "", **kw) -> str:
    """Draft first-contact message. Internal only - never shown on the public page."""
    channel_note = {
        "whatsapp": "This is a WhatsApp message. Keep it very short, no subject line, "
                    "no formal letter structure.",
        "email": "This is an email body. Slightly more structured but still brief.",
    }.get(channel, "")

    user = (
        f"Business: {business_name or 'the business'}\n"
        f"Owner name: {owner_name or 'unknown - do not guess, avoid using a name'}\n"
        f"Sender name: {sender or 'a local web developer'}\n"
        f"Preview link to include: {preview_url or 'none - do not invent one'}\n"
        f"Channel: {channel}. {channel_note}\n\n"
        f"{_findings_block(scorecard, findings)}\n\nWrite the message."
    )
    out = _call(
        [{"role": "system", "content": OUTREACH_SYSTEM},
         {"role": "user", "content": user}],
        temperature=0.6, max_tokens=300, **kw
    )
    if out:
        return out

    issue = scorecard.top_issues[0]["title"].lower() if scorecard.top_issues else "a few issues"
    signoff = f"\n\n- {sender}" if sender else ""
    return (
        f"Hi{' ' + owner_name if owner_name else ''} - I ran a quick check on "
        f"{business_name or 'your website'} and found {issue}. "
        "I put together a short report showing what visitors see. "
        f"Want me to send it over?{signoff}"
    )


def classify_business(html_text: str, **kw) -> dict:
    """Best-effort extraction of business type and location from page text.
    Returns {} on any failure - callers must handle that."""
    system = (
        "Extract structured data from website text. Respond with ONLY a JSON object, "
        "no markdown fences, no explanation. Keys: business_name, industry, city, "
        "country, services (array of max 4 strings). Use null for anything not clearly "
        "stated. Never guess."
    )
    out = _call(
        [{"role": "system", "content": system},
         {"role": "user", "content": html_text[:4000]}],
        temperature=0.0, max_tokens=300, **kw
    )
    if not out:
        return {}
    cleaned = out.replace("```json", "").replace("```", "").strip()
    try:
        return json.loads(cleaned)
    except ValueError:
        logger.warning("Could not parse classification JSON.")
        return {}
