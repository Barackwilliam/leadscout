"""
Audit one site from the terminal.

    python manage.py audit_url jamiitek.com
    python manage.py audit_url example.com --depth deep --save
"""

from django.core.management.base import BaseCommand

from audits.engine import pipeline
from audits.services import run_and_store


BAR_WIDTH = 24


def bar(value):
    if value is None:
        return "—"
    filled = round((value / 100) * BAR_WIDTH)
    return "█" * filled + "·" * (BAR_WIDTH - filled)


class Command(BaseCommand):
    help = "Run the audit pipeline against a URL and print the result."

    def add_arguments(self, parser):
        parser.add_argument("url")
        parser.add_argument("--depth", default="quick",
                            choices=["quick", "standard", "deep"])
        parser.add_argument("--save", action="store_true",
                            help="Persist the audit and create/update a Lead.")
        parser.add_argument("--name", default="", help="Known business name.")

    def handle(self, *args, **opts):
        url, depth = opts["url"], opts["depth"]
        self.stdout.write(f"\nScanning {url} ({depth})...\n")

        if opts["save"]:
            audit = run_and_store(url, depth=depth, business_name=opts["name"],
                                  attach_lead=True)
            if not audit.ok:
                self.stderr.write(self.style.ERROR(f"  {audit.error}"))
                return
            report = None
            scores = {
                "design": audit.score_design, "mobile": audit.score_mobile,
                "speed": audit.score_speed, "seo": audit.score_seo,
                "trust": audit.score_trust,
            }
            overall, grade = audit.overall, audit.grade
            headline, summary = audit.headline, audit.summary
            opp, opp_label = audit.opportunity, audit.opportunity_label
            findings = audit.findings
            outreach = audit.outreach_draft
            psi = audit.pagespeed or {}
            psi_error = "" if psi else "PageSpeed returned nothing"
        else:
            report = pipeline.run(url, depth=depth, business_name=opts["name"])
            if not report.ok:
                self.stderr.write(self.style.ERROR(f"  {report.error}"))
                return
            card = report.scorecard
            scores, overall, grade = card.scores, card.overall, card.grade
            headline, summary = card.headline, report.summary
            opp, opp_label = card.opportunity, card.opportunity_label
            findings = [f.as_dict() for f in report.findings]
            outreach = report.outreach_draft
            result = report.pagespeed_mobile
            psi = {}
            psi_error = ""
            if result:
                if result.ok:
                    psi = {
                        "performance": result.performance,
                        "accessibility": result.accessibility,
                        "best_practices": result.best_practices,
                        "seo": result.seo,
                        "lcp_ms": result.lcp_ms,
                        "cls": result.cls,
                        "tbt_ms": result.tbt_ms,
                        "opportunities": result.opportunities,
                    }
                else:
                    psi_error = result.error

        style = (self.style.ERROR if overall < 40
                 else self.style.WARNING if overall < 70 else self.style.SUCCESS)

        self.stdout.write("─" * 58)
        self.stdout.write(style(f"  OVERALL  {overall}/100   {grade}"))
        self.stdout.write(f"  {headline}")
        self.stdout.write("─" * 58)

        for name, value in scores.items():
            self.stdout.write(f"  {name.upper():<8} {str(value):>3}  {bar(value)}")

        self.stdout.write("─" * 58)
        self.stdout.write(f"  Lead opportunity: {opp}/100  ({opp_label})")
        self.stdout.write("─" * 58)

        problems = [f for f in findings if f.get("penalty", 0) > 0]
        self.stdout.write(f"\n  {len(problems)} issues found:\n")
        for f in problems:
            marker = {"critical": "!!", "major": " !", "minor": "  "}.get(f["severity"], "  ")
            self.stdout.write(f"  {marker} {f['title']}")
            if f.get("detail"):
                self.stdout.write(f"       {f['detail']}")

        if depth == "deep":
            self.stdout.write("─" * 58)
            if psi:
                self.stdout.write("  GOOGLE PAGESPEED (mobile, measured from Google's lab")
                self.stdout.write("  — not affected by your own connection)\n")
                for label, key in [("Performance", "performance"),
                                   ("Accessibility", "accessibility"),
                                   ("Best practices", "best_practices"),
                                   ("SEO", "seo")]:
                    value = psi.get(key)
                    if value is not None:
                        self.stdout.write(
                            f"  {label:<15} {value:>3}  {bar(value)}"
                        )

                lcp, cls, tbt = psi.get("lcp_ms"), psi.get("cls"), psi.get("tbt_ms")
                self.stdout.write("")
                if lcp:
                    verdict = "good" if lcp <= 2500 else "needs work" if lcp <= 4000 else "poor"
                    self.stdout.write(f"  Largest paint  {lcp/1000:.1f}s   ({verdict})")
                if cls is not None:
                    verdict = "good" if cls <= 0.1 else "needs work" if cls <= 0.25 else "poor"
                    self.stdout.write(f"  Layout shift   {cls:.3f}  ({verdict})")
                if tbt is not None:
                    self.stdout.write(f"  Blocking time  {tbt}ms")

                # Where the two measurements disagree, Google is the one to trust.
                local = scores.get("speed")
                google = psi.get("performance")
                if local is not None and google is not None and abs(local - google) >= 20:
                    self.stdout.write(self.style.WARNING(
                        f"\n  Note: local speed check said {local}, Google says {google}. "
                        f"\n  Trust Google - the local number includes the distance from "
                        f"\n  your laptop to the server."
                    ))

                opportunities = psi.get("opportunities") or []
                if opportunities:
                    self.stdout.write("\n  Biggest wins available:")
                    for o in opportunities[:4]:
                        self.stdout.write(
                            f"    -{o['savings_ms']/1000:.1f}s  {o['title'][:46]}"
                        )
            else:
                self.stdout.write(self.style.WARNING(
                    f"  PageSpeed unavailable: {psi_error or 'no result'}"
                ))
                self.stdout.write(
                    "  Without it, SPEED is measured from your own machine and\n"
                    "  includes your distance to the server. Get a free key at\n"
                    "  console.cloud.google.com and set PAGESPEED_API_KEY in .env."
                )

        if summary:
            self.stdout.write(f"\n  SUMMARY\n  {summary}\n")
        if outreach:
            self.stdout.write(f"\n  OUTREACH DRAFT\n  {outreach}\n")

        if opts["save"]:
            self.stdout.write(self.style.SUCCESS(f"\n  Saved. Audit id: {audit.id}\n"))
