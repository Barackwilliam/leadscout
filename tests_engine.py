"""
Offline test of the scoring engine.

Feeds two synthetic pages through heuristics + scorer without touching the
network, so you can verify the scoring behaves before pointing it at real sites.

    python tests_engine.py
"""

import os
import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
os.environ.setdefault("DEBUG", "True")
django.setup()

from audits.engine.fetcher import FetchResult          # noqa: E402
from audits.engine import heuristics, scorer           # noqa: E402


UGLY = """
<html>
<head><title>Home</title>
<script src="https://code.jquery.com/jquery-1.9.1.min.js"></script>
<script src="a.js"></script><script src="b.js"></script>
<script src="c.js"></script><script src="d.js"></script>
</head>
<body>
<table><tr><td><table><tr><td>
<font size="4"><center>WELCOME TO ACME SERVICES</center></font>
<div style="width:980px">
  <img src="banner.gif">
  <img src="p1.jpg"><img src="p2.jpg"><img src="p3.jpg">
  <img src="p4.jpg"><img src="p5.jpg"><img src="p6.jpg">
  <img src="p7.jpg"><img src="p8.jpg">
  <p>We provide services for your business. Lorem ipsum dolor sit amet,
  consectetur adipiscing elit sed do eiusmod tempor.</p>
  <p>Call us on 0754 123 456 during working hours for all your service needs
  across the region. We have been serving customers for many years with
  quality workmanship and honest pricing you can depend on every time.</p>
</div>
<div style="width:1100px"></div><div style="width:960px"></div>
&copy; 2016 Acme Services
</td></tr></table></td></tr></table>
</body></html>
"""

GOOD = """
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Acme Plumbing — Emergency Plumbers in Dar es Salaam</title>
<meta name="description" content="Licensed plumbers serving Dar es Salaam. Same-day callouts, fixed pricing, 12-month guarantee on all work.">
<meta property="og:title" content="Acme Plumbing">
<script type="application/ld+json">{"@type":"LocalBusiness"}</script>
<style>@media (max-width:600px){.grid{display:block}}</style>
</head>
<body>
<h1>Emergency plumbers in Dar es Salaam</h1>
<img src="team.webp" alt="Our team on a callout" loading="lazy">
<img src="van.webp" alt="Acme service van" loading="lazy">
<p>We handle burst pipes, blocked drains and water heater faults across Dar es
Salaam. Most callouts are answered the same day, and every job carries a
twelve-month guarantee. Our team is fully licensed and insured, and we quote a
fixed price before starting any work so there are no surprises on the invoice.
We have served homes and businesses across the city since 2015.</p>
<a href="tel:+255754123456">Call us</a>
<a href="https://wa.me/255754123456">WhatsApp</a>
<a href="https://facebook.com/acme">Facebook</a>
&copy; 2026 Acme Plumbing
</body></html>
"""


def fake(html, **kw):
    defaults = dict(
        url="https://example.com/", requested_url="https://example.com/",
        status_code=200, html=html, elapsed_ms=600,
        bytes_downloaded=len(html), is_https=True, ssl_valid=True,
    )
    defaults.update(kw)
    return FetchResult(**defaults)


def report(label, fr):
    findings = heuristics.run_all(fr)
    card = scorer.score(findings)

    print("\n" + "=" * 62)
    print(f"  {label}")
    print("=" * 62)
    print(f"  OVERALL {card.overall}/100  ({card.grade})")
    print(f"  {card.headline}")
    print("-" * 62)
    for bucket, value in card.scores.items():
        filled = round(value / 5)
        print(f"  {bucket.upper():<8} {value:>3}  {'█' * filled}{'·' * (20 - filled)}")
    print("-" * 62)
    print(f"  Lead opportunity: {card.opportunity}/100 ({card.opportunity_label})")
    print(f"  {card.critical_count} critical, {card.major_count} major")
    print("-" * 62)
    for f in findings:
        if f.penalty > 0:
            mark = {"critical": "!!", "major": " !"}.get(f.severity, "  ")
            print(f"  {mark} [{f.bucket:<6}] -{f.penalty:<3} {f.title}")
        else:
            print(f"     [context] {f.title}")


report("SYNTHETIC OUTDATED SITE", fake(UGLY, elapsed_ms=3800))
report("SYNTHETIC MODERN SITE", fake(GOOD, elapsed_ms=420))
report("NO HTTPS, DEAD PAGE", fake("<html><body>Coming soon</body></html>",
                                   is_https=False, ssl_valid=False, elapsed_ms=5200))
print()
