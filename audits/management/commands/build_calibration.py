"""
Build calibration.json from leads you've already audited.

Closes the loop: discover → batch_audit → build_calibration → calibrate.
Instead of hand-picking target sites, it takes everything that already scored
badly and drops it into the target list.

    python manage.py build_calibration --max-score 50 --limit 12
    python manage.py build_calibration --max-score 45 --built jamiitek.com,mmexy.com

The --built list is remembered in the existing calibration.json, so you only
have to type it once.
"""

import json
import os

from django.core.management.base import BaseCommand

from audits.models import Lead


class Command(BaseCommand):
    help = "Generate calibration.json target list from low-scoring audited leads."

    def add_arguments(self, parser):
        parser.add_argument("--out", default="calibration.json")
        parser.add_argument("--max-score", type=int, default=50,
                            help="Leads at or below this become targets.")
        parser.add_argument("--limit", type=int, default=12)
        parser.add_argument("--built", default="",
                            help="Comma-separated sites you built. "
                                 "Reuses the existing file's list if omitted.")

    def handle(self, *args, **opts):
        built = [s.strip() for s in opts["built"].split(",") if s.strip()]

        if not built and os.path.exists(opts["out"]):
            try:
                with open(opts["out"], encoding="utf-8") as fh:
                    built = json.load(fh).get("built") or []
                self.stdout.write(f"  Keeping {len(built)} built sites from {opts['out']}.")
            except (json.JSONDecodeError, OSError):
                pass

        if not built:
            self.stderr.write(self.style.ERROR(
                "  No built sites. Pass --built with the sites you made."))
            return

        # Don't let your own sites leak into the target list - that's exactly
        # the mistake that makes a calibration run meaningless.
        built_bare = {self._bare(b) for b in built}

        candidates = (Lead.objects
                      .filter(latest_score__isnull=False,
                              latest_score__lte=opts["max_score"])
                      .order_by("latest_score"))

        targets, skipped = [], 0
        for lead in candidates:
            bare = self._bare(lead.website)
            if bare in built_bare:
                skipped += 1
                continue
            targets.append((bare, lead.latest_score, lead.business_name))
            if len(targets) >= opts["limit"]:
                break

        if not targets:
            self.stdout.write(self.style.WARNING(
                f"\n  No audited leads at or below {opts['max_score']}.\n"
                f"  Run discover + batch_audit first, or raise --max-score.\n"))
            return

        payload = {
            "built": built,
            "target": [t[0] for t in targets],
        }
        with open(opts["out"], "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)

        self.stdout.write(f"\n  {len(targets)} targets written to {opts['out']}:\n")
        for domain, score, name in targets:
            label = f" — {name[:32]}" if name else ""
            self.stdout.write(f"    {score:>3}  {domain}{label}")
        if skipped:
            self.stdout.write(f"\n  Skipped {skipped} of your own sites.")

        self.stdout.write(
            f"\n  Next:\n    python manage.py calibrate --config {opts['out']} "
            f"--save-csv report.csv\n"
        )

    @staticmethod
    def _bare(url):
        host = url.split("://")[-1].split("/")[0].lower()
        return host[4:] if host.startswith("www.") else host
