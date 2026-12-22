"""
Calibration: does the scoring agree with your own judgement?

This is the test that has to pass before the scanner goes anywhere near a
client. Synthetic tests only prove the code runs. This proves the numbers mean
something.

You give it two lists:

  BUILT   sites you made and stand behind. These must score high.
  TARGET  sites you already believe are outdated. These must score low.

If the two groups overlap, the penalties in heuristics.py are wrong and no
amount of frontend polish will save the tool - you'd be showing a business
owner a number that contradicts what their own eyes tell them.

    python manage.py calibrate --config calibration.json
    python manage.py calibrate --config calibration.json --save-csv report.csv

calibration.json:
{
  "built":  ["jamiitek.com", "mayila-herbal.co.tz"],
  "target": ["someoldsite.co.tz", "anotherone.com"]
}
"""

import csv
import json
import statistics
import time
from collections import Counter

from django.core.management.base import BaseCommand, CommandError

from audits.engine import pipeline

# A site you built should clear this. A target should fall below it.
PASS_FLOOR = 70
TARGET_CEILING = 55


class Command(BaseCommand):
    help = "Check that the scoring separates sites you built from sites you'd pitch."

    def add_arguments(self, parser):
        parser.add_argument("--config", required=True,
                            help="JSON file with 'built' and 'target' URL lists.")
        parser.add_argument("--delay", type=float, default=2.0)
        parser.add_argument("--save-csv", default="",
                            help="Write per-site results to a CSV.")

    def handle(self, *args, **opts):
        try:
            with open(opts["config"], encoding="utf-8") as fh:
                config = json.load(fh)
        except FileNotFoundError:
            raise CommandError(f"No config file at {opts['config']}")
        except json.JSONDecodeError as exc:
            raise CommandError(f"Config isn't valid JSON: {exc}")

        built = config.get("built") or []
        target = config.get("target") or []
        if not built or not target:
            raise CommandError("Config needs both 'built' and 'target' lists.")

        rows = []
        rows += self._scan_group("BUILT", built, opts["delay"])
        rows += self._scan_group("TARGET", target, opts["delay"])

        self._report(rows)

        if opts["save_csv"]:
            self._write_csv(rows, opts["save_csv"])
            self.stdout.write(f"\n  Wrote {opts['save_csv']}\n")

    # ------------------------------------------------------------------

    def _scan_group(self, group, urls, delay):
        self.stdout.write(f"\n  Scanning {len(urls)} {group.lower()} sites...\n")
        rows = []
        for i, url in enumerate(urls, 1):
            self.stdout.write(f"    [{i}/{len(urls)}] {url:<40} ", ending="")
            self.stdout.flush()

            report = pipeline.run(url, depth=pipeline.QUICK)
            if not report.ok:
                self.stdout.write(self.style.ERROR(report.error[:44]))
                rows.append({"group": group, "url": url, "ok": False,
                             "error": report.error, "codes": []})
                if i < len(urls):
                    time.sleep(delay)
                continue

            card = report.scorecard
            expected_pass = (group == "BUILT" and card.overall >= PASS_FLOOR) or \
                            (group == "TARGET" and card.overall <= TARGET_CEILING)

            style = self.style.SUCCESS if expected_pass else self.style.ERROR
            self.stdout.write(style(
                f"{card.overall:>3}/100  opp {card.opportunity:>3}  "
                f"{'ok' if expected_pass else 'MISMATCH'}"
            ))

            rows.append({
                "group": group, "url": report.url, "ok": True, "error": "",
                "overall": card.overall, "grade": card.grade,
                "opportunity": card.opportunity,
                "agrees": expected_pass,
                "codes": [f.code for f in report.findings if f.penalty > 0],
                **{f"score_{k}": v for k, v in card.scores.items()},
            })

            if i < len(urls):
                time.sleep(delay)
        return rows

    # ------------------------------------------------------------------

    def _report(self, rows):
        good = [r for r in rows if r["ok"]]
        built = [r for r in good if r["group"] == "BUILT"]
        target = [r for r in good if r["group"] == "TARGET"]

        if not built or not target:
            self.stderr.write(self.style.ERROR(
                "\n  Not enough sites scanned successfully to calibrate.\n"))
            return

        b_scores = [r["overall"] for r in built]
        t_scores = [r["overall"] for r in target]

        self.stdout.write("\n" + "=" * 64)
        self.stdout.write("  CALIBRATION REPORT")
        self.stdout.write("=" * 64)

        self._group_line("BUILT ", b_scores)
        self._group_line("TARGET", t_scores)

        gap = min(b_scores) - max(t_scores)
        self.stdout.write("-" * 64)

        if gap > 0:
            self.stdout.write(self.style.SUCCESS(
                f"  Clean separation. Worst site you built ({min(b_scores)}) still "
                f"beats\n  the best target ({max(t_scores)}) by {gap} points."
            ))
        else:
            overlap = [r for r in built if r["overall"] <= max(t_scores)]
            self.stdout.write(self.style.ERROR(
                f"  The groups OVERLAP by {abs(gap)} points. The scoring does not "
                f"yet\n  match your judgement. {len(overlap)} of your own sites score "
                f"at or below\n  a site you'd pitch to."
            ))

        mismatches = [r for r in good if not r["agrees"]]
        if mismatches:
            self.stdout.write("-" * 64)
            self.stdout.write(f"  {len(mismatches)} sites landed on the wrong side:\n")
            for r in mismatches:
                want = f">= {PASS_FLOOR}" if r["group"] == "BUILT" else f"<= {TARGET_CEILING}"
                self.stdout.write(
                    f"    [{r['group']}] {r['url'][:38]:<38} {r['overall']:>3}  (wanted {want})"
                )

        # Which checks are actually doing the separating? A check that fires on
        # both groups equally is noise - it costs score without discriminating.
        self.stdout.write("-" * 64)
        self.stdout.write("  Which checks separate the groups:\n")

        b_hits = Counter(c for r in built for c in set(r["codes"]))
        t_hits = Counter(c for r in target for c in set(r["codes"]))
        all_codes = set(b_hits) | set(t_hits)

        signal = []
        for code in all_codes:
            b_rate = b_hits[code] / len(built)
            t_rate = t_hits[code] / len(target)
            signal.append((t_rate - b_rate, code, b_rate, t_rate))
        signal.sort(reverse=True)

        for diff, code, b_rate, t_rate in signal[:8]:
            if diff <= 0.15:
                continue
            self.stdout.write(
                f"    +{diff:.0%}  {code:<26} built {b_rate:.0%} / target {t_rate:.0%}"
            )

        noise = [(c, b, t) for d, c, b, t in signal if abs(d) < 0.1 and (b > 0.3 or t > 0.3)]
        if noise:
            self.stdout.write("\n  Fires on both groups equally - consider lowering "
                              "these penalties:\n")
            for code, b_rate, t_rate in noise[:5]:
                self.stdout.write(
                    f"    ~     {code:<26} built {b_rate:.0%} / target {t_rate:.0%}"
                )

        self.stdout.write("=" * 64)

        if gap > 0 and not mismatches:
            self.stdout.write(self.style.SUCCESS(
                "\n  Scoring is calibrated. Safe to put the scanner in front of "
                "clients.\n"))
        else:
            self.stdout.write(self.style.WARNING(
                "\n  Tune the penalties in audits/engine/heuristics.py and run this "
                "again\n  before showing the scanner to anyone.\n"))

    def _group_line(self, label, scores):
        mean = statistics.mean(scores)
        self.stdout.write(
            f"  {label}  n={len(scores):<3} "
            f"low {min(scores):>3}   avg {mean:>5.1f}   high {max(scores):>3}"
        )

    def _write_csv(self, rows, path):
        fields = ["group", "url", "ok", "overall", "grade", "opportunity", "agrees",
                  "score_design", "score_mobile", "score_speed", "score_seo",
                  "score_trust", "error"]
        with open(path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            for r in rows:
                writer.writerow(r)
