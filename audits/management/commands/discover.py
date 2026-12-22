"""
Harvest candidate business websites from directory or listing pages.

Point it at any page that links out to businesses - a Yellow Pages category, a
chamber of commerce member list, an association directory, a "our clients" page.
It pulls every outbound domain, throws away the noise (social, CDNs, gov, other
agencies) and writes a CSV that batch_audit can eat directly.

    python manage.py discover --url https://some-directory.co.tz/category/hardware
    python manage.py discover --file listing_pages.txt --out candidates.csv

Then:
    python manage.py batch_audit --file candidates.csv --delay 2
    python manage.py build_calibration --max-score 50

This is deliberately not a Google Places integration. Places bills per request
and you don't need thousands of leads - you need fifty real ones.
"""

import csv
import re
import time
from urllib.parse import urljoin, urlparse

from django.core.management.base import BaseCommand, CommandError

from audits.engine.fetcher import FetchError, fetch

# Domains that are never a lead. Social, infrastructure, and the platforms
# themselves. Matched as substrings against the hostname.
NOISE = {
    "facebook.", "instagram.", "twitter.", "x.com", "linkedin.", "youtube.",
    "youtu.be", "tiktok.", "pinterest.", "whatsapp.", "wa.me", "t.me",
    "telegram.", "google.", "gstatic.", "googleapis.", "gmail.",
    "cloudflare.", "cloudfront.", "jsdelivr.", "unpkg.", "cdnjs.",
    "bootstrapcdn.", "fontawesome.", "w3.org", "schema.org",
    "wordpress.org", "wix.com", "squarespace.com", "godaddy.com",
    "wp.me", "gravatar.", "doubleclick.", "googletagmanager.",
    "apple.com", "microsoft.com", "adobe.com", "mozilla.org",
    "paypal.", "visa.", "mastercard.",
    "go.tz", "gov.", "ac.tz", "edu.",       # government and academic
}

# Anchor text that means "this is a nav link", not a business.
NAV_WORDS = re.compile(
    r"^(home|about|contact|privacy|terms|login|sign|next|prev|more|back|menu|"
    r"search|share|cookie|sitemap|faq|blog|news|\d+)$", re.I
)


class Command(BaseCommand):
    help = "Pull candidate business websites out of directory listing pages."

    def add_arguments(self, parser):
        parser.add_argument("--url", help="A single listing page to harvest.")
        parser.add_argument("--file", help="Text file of listing page URLs, one per line.")
        parser.add_argument("--out", default="candidates.csv")
        parser.add_argument("--delay", type=float, default=2.0)
        parser.add_argument("--exclude", default="",
                            help="Comma-separated extra domains to skip (e.g. your own).")
        parser.add_argument("--city", default="", help="Fill the city column.")
        parser.add_argument("--industry", default="", help="Fill the industry column.")

    def handle(self, *args, **opts):
        pages = []
        if opts["url"]:
            pages.append(opts["url"])
        if opts["file"]:
            try:
                with open(opts["file"], encoding="utf-8") as fh:
                    pages += [ln.strip() for ln in fh
                              if ln.strip() and not ln.startswith("#")]
            except FileNotFoundError:
                raise CommandError(f"No file at {opts['file']}")
        if not pages:
            raise CommandError("Give me --url or --file.")

        extra_noise = {d.strip().lower() for d in opts["exclude"].split(",") if d.strip()}

        found = {}          # domain -> business name guess
        for i, page in enumerate(pages, 1):
            self.stdout.write(f"  [{i}/{len(pages)}] {page[:60]} ... ", ending="")
            self.stdout.flush()
            try:
                hits = self._harvest(page, extra_noise)
            except FetchError as exc:
                self.stdout.write(self.style.ERROR(str(exc)[:40]))
                continue

            new = 0
            for domain, name in hits.items():
                if domain not in found:
                    found[domain] = name
                    new += 1
                elif not found[domain] and name:
                    found[domain] = name
            self.stdout.write(self.style.SUCCESS(f"{len(hits)} links, {new} new"))

            if i < len(pages):
                time.sleep(opts["delay"])

        if not found:
            self.stdout.write(self.style.WARNING(
                "\n  Nothing found. Either the page loads its listings with "
                "JavaScript\n  (this only reads plain HTML), or the links are all "
                "internal.\n"))
            return

        with open(opts["out"], "w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["website", "business_name", "city", "industry"])
            for domain, name in sorted(found.items()):
                writer.writerow([domain, name, opts["city"], opts["industry"]])

        self.stdout.write(self.style.SUCCESS(
            f"\n  {len(found)} candidate sites → {opts['out']}\n"
        ))
        self.stdout.write(
            f"  Next:\n"
            f"    python manage.py batch_audit --file {opts['out']} --delay 2\n"
            f"    python manage.py build_calibration --max-score 50\n"
        )

    # ------------------------------------------------------------------

    def _harvest(self, page_url, extra_noise):
        from bs4 import BeautifulSoup

        result = fetch(page_url)
        soup = BeautifulSoup(result.html, "html.parser")
        source_host = urlparse(result.url).hostname or ""

        hits = {}
        for anchor in soup.find_all("a", href=True):
            href = urljoin(result.url, anchor["href"])
            parsed = urlparse(href)

            if parsed.scheme not in ("http", "https"):
                continue

            host = (parsed.hostname or "").lower()
            if not host or host == source_host:
                continue
            # Treat www and bare domain as the same site.
            bare = host[4:] if host.startswith("www.") else host
            if bare == (source_host[4:] if source_host.startswith("www.") else source_host):
                continue

            if any(n in host for n in NOISE):
                continue
            if any(n in host for n in extra_noise):
                continue
            if host.count(".") > 3:          # deep subdomains are usually assets
                continue

            text = anchor.get_text(" ", strip=True)
            if NAV_WORDS.match(text or ""):
                text = ""
            # A link whose text is just the URL tells us nothing about the name.
            if text and (text.lower().startswith("http") or text.lower() == bare):
                text = ""

            if bare not in hits or (not hits[bare] and text):
                hits[bare] = text[:120]

        return hits
