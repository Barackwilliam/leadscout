"""
Audit many sites at once.

    python manage.py batch_audit --file leads.csv
    python manage.py batch_audit --pending --depth standard --limit 50
    python manage.py batch_audit --hot --depth deep --limit 10

CSV format (header row required, only 'website' is mandatory):
    website,business_name,city,industry

Run this on your own machine, not on Render. It's slow by design - the delay
between requests keeps you from hammering small servers, which is both polite
and the difference between "a crawler" and "an attack" in a hosting company's logs.
"""

import csv
import time

from django.core.management.base import BaseCommand

from audits.engine import pipeline
from audits.models import Lead
from audits.services import run_and_store


class Command(BaseCommand):
    help = "Run the audit pipeline against many sites."

    def add_arguments(self, parser):
        parser.add_argument("--file", help="CSV of sites to import and audit.")
        parser.add_argument("--pending", action="store_true",
                            help="Audit leads that have never been audited.")
        parser.add_argument("--hot", action="store_true",
                            help="Re-audit leads with opportunity >= 70.")
        parser.add_argument("--depth", default="quick",
                            choices=["quick", "standard", "deep"])
        parser.add_argument("--limit", type=int, default=25)
        parser.add_argument("--delay", type=float, default=2.0,
                            help="Seconds between requests. Don't set this to 0.")

    def handle(self, *args, **opts):
        targets = []

        if opts["file"]:
            with open(opts["file"], newline="", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    website = (row.get("website") or "").strip()
                    if not website:
                        continue
                    targets.append({
                        "website": website,
                        "business_name": (row.get("business_name") or "").strip(),
                        "city": (row.get("city") or "").strip(),
                        "industry": (row.get("industry") or "").strip(),
                    })
        elif opts["pending"]:
            qs = Lead.objects.filter(audits__isnull=True)[:opts["limit"]]
            targets = [{"website": l.website, "business_name": l.business_name,
                        "city": l.city, "industry": l.industry} for l in qs]
        elif opts["hot"]:
            qs = Lead.objects.filter(opportunity__gte=70)[:opts["limit"]]
            targets = [{"website": l.website, "business_name": l.business_name,
                        "city": l.city, "industry": l.industry} for l in qs]
        else:
            self.stderr.write(self.style.ERROR(
                "Pick one: --file, --pending or --hot."))
            return

        targets = targets[:opts["limit"]]
        total = len(targets)
        self.stdout.write(f"\nAuditing {total} sites at depth '{opts['depth']}'.\n")

        done = failed = 0
        for i, t in enumerate(targets, 1):
            label = t["business_name"] or t["website"]
            self.stdout.write(f"[{i}/{total}] {label} ... ", ending="")
            self.stdout.flush()

            try:
                audit = run_and_store(
                    t["website"], depth=opts["depth"],
                    business_name=t["business_name"],
                    source=Lead.Source.DIRECTORY if opts["file"] else Lead.Source.MANUAL,
                )
            except Exception as exc:
                failed += 1
                self.stdout.write(self.style.ERROR(f"crashed: {exc.__class__.__name__}"))
                continue

            if not audit.ok:
                failed += 1
                self.stdout.write(self.style.WARNING(audit.error[:60]))
                continue

            # Backfill anything the CSV knew that the audit couldn't guess.
            if audit.lead:
                changed = []
                for field in ("city", "industry"):
                    if t.get(field) and not getattr(audit.lead, field):
                        setattr(audit.lead, field, t[field])
                        changed.append(field)
                if t.get("business_name") and not audit.lead.business_name:
                    audit.lead.business_name = t["business_name"]
                    changed.append("business_name")
                if changed:
                    audit.lead.save(update_fields=changed + ["updated_at"])

            done += 1
            style = (self.style.ERROR if audit.overall < 40
                     else self.style.WARNING if audit.overall < 70 else self.style.SUCCESS)
            self.stdout.write(style(
                f"{audit.overall}/100  opp {audit.opportunity} ({audit.opportunity_label})"
            ))

            if i < total:
                time.sleep(opts["delay"])

        self.stdout.write(f"\nDone. {done} audited, {failed} failed.\n")

        hot = Lead.objects.filter(opportunity__gte=75).order_by("-opportunity")[:10]
        if hot:
            self.stdout.write("Best leads right now:\n")
            for l in hot:
                self.stdout.write(f"  {l.opportunity:>3}  {l.business_name or l.website}")
            self.stdout.write("")
