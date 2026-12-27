"""
Fetches a page safely.

Everything downstream depends on this, so it does three jobs carefully:
  1. Normalises whatever the user typed into a real URL.
  2. Refuses to fetch private/internal addresses (SSRF guard) - important because
     the scan endpoint is public and anyone can put anything in that box.
  3. Caps download size and time so one bad site can't hang a worker.

Zero cost. Pure stdlib + requests.
"""

from __future__ import annotations

import ipaddress
import socket
import ssl
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse, urlunparse

import requests

USER_AGENT = (
    "Mozilla/5.0 (compatible; LeadScoutBot/1.0; +https://jamiitek.com/scanner)"
)
# Second look for sites that hand robots an empty page or a cookie wall: the
# same phone Chrome that Google PageSpeed uses, still naming us at the end.
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 11; moto g power (2022)) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36 LeadScout/1.0"
)

MAX_BYTES = 3 * 1024 * 1024      # 3 MB of HTML is already absurd
CONNECT_TIMEOUT = 6
READ_TIMEOUT = 15


class FetchError(Exception):
    """Raised when a page genuinely cannot be fetched."""


@dataclass
class FetchResult:
    url: str                      # final URL after redirects
    requested_url: str
    status_code: int
    html: str
    headers: dict = field(default_factory=dict)
    elapsed_ms: int = 0
    bytes_downloaded: int = 0
    is_https: bool = False
    ssl_valid: bool = False
    redirected: bool = False
    truncated: bool = False


def normalise_url(raw: str) -> str:
    """'jamiitek.com' -> 'https://jamiitek.com/'. Assume https, people rarely type it."""
    raw = (raw or "").strip()
    if not raw:
        raise FetchError("No URL given.")

    if "://" not in raw:
        raw = "https://" + raw

    parts = urlparse(raw)
    if parts.scheme not in ("http", "https"):
        raise FetchError("Only http and https addresses can be scanned.")
    if not parts.netloc:
        raise FetchError("That doesn't look like a web address.")

    return urlunparse((parts.scheme, parts.netloc, parts.path or "/", "", parts.query, ""))


def _resolve_is_public(hostname: str) -> bool:
    """Block localhost, LAN ranges, link-local and cloud metadata endpoints."""
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        raise FetchError(f"Can't find a server at {hostname}.")

    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False
    return True


def check_ssl(hostname: str, port: int = 443, timeout: int = 6) -> bool:
    """Does the certificate actually validate? Expired certs are a strong signal
    that nobody has touched this site in a long time."""
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((hostname, port), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=hostname) as ssock:
                return bool(ssock.getpeercert())
    except Exception:
        return False


def fetch(raw_url: str, *, verify_ssl: bool = True, user_agent: str = "") -> FetchResult:
    url = normalise_url(raw_url)
    parts = urlparse(url)
    hostname = parts.hostname

    if not hostname:
        raise FetchError("That doesn't look like a web address.")
    if not _resolve_is_public(hostname):
        raise FetchError("That address points to a private network and can't be scanned.")

    started = time.perf_counter()
    session = requests.Session()
    session.headers.update({
        "User-Agent": user_agent or USER_AGENT,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9,sw;q=0.8",
    })

    try:
        response = session.get(
            url,
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
            allow_redirects=True,
            stream=True,
            verify=verify_ssl,
        )
    except requests.exceptions.SSLError:
        # Retry without verification so we can still audit the site and
        # report the broken certificate as a finding rather than a dead end.
        try:
            response = session.get(
                url, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
                allow_redirects=True, stream=True, verify=False,
            )
        except requests.RequestException as exc:
            raise FetchError(f"Couldn't reach the site: {exc.__class__.__name__}")
    except requests.exceptions.Timeout:
        raise FetchError("The site took too long to respond.")
    except requests.RequestException as exc:
        raise FetchError(f"Couldn't reach the site: {exc.__class__.__name__}")

    chunks, total, truncated = [], 0, False
    for chunk in response.iter_content(chunk_size=32768):
        chunks.append(chunk)
        total += len(chunk)
        if total >= MAX_BYTES:
            truncated = True
            break
    response.close()

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    body = b"".join(chunks)
    encoding = response.encoding or "utf-8"
    html = body.decode(encoding, errors="replace")

    final_parts = urlparse(response.url)
    is_https = final_parts.scheme == "https"

    return FetchResult(
        url=response.url,
        requested_url=url,
        status_code=response.status_code,
        html=html,
        headers={k.lower(): v for k, v in response.headers.items()},
        elapsed_ms=elapsed_ms,
        bytes_downloaded=total,
        is_https=is_https,
        ssl_valid=check_ssl(final_parts.hostname) if is_https else False,
        redirected=len(response.history) > 0,
        truncated=truncated,
    )
