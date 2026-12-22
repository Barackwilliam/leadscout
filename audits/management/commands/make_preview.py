"""
Generate a before/after hero for one business.

    python manage.py make_preview --url someclient.co.tz
    python manage.py make_preview --lead <uuid>
    python manage.py make_preview --hot --limit 5

Costs one page fetch and one LLM call per site, so it is never run in bulk over
the whole lead list. Build previews for leads who replied, or for a handful of
hot leads you picked deliberately.
"""

from django.core.management.base import BaseCommand, CommandError

from audits.models import Lead
from audits.services import build_preview, run_and_store


class Command(BaseCommand):
    help = "Build a rebuilt-hero preview for a lead."

    def add_arguments(self, parser):
        parser.add_argument("--url", help="Audit this URL first, then build.")
        parser.add_argument("--lead", help="Lead UUID.")
        parser.add_argument("--hot", action="store_true",
                            help="Build for leads with opportunity >= 75.")
        parser.add_argument("--limit", type=int, default=5)
        parser.add_argument("--base", default="http://localhost:8000",
                            help="Base URL used when printing the shareable link.")

    def handle(self, *args, **opts):
        leads = []

        if opts["url"]:
            audit = run_and_store(opts["url"], depth="quick", attach_lead=True)
            if not audit.ok or not audit.lead:
                raise CommandError(audit.error or "Couldn't audit that URL.")
            leads = [audit.lead]
        elif opts["lead"]:
            try:
                leads = [Lead.objects.get(pk=opts["lead"])]
            except Lead.DoesNotExist:
                raise CommandError("No lead with that id.")
        elif opts["hot"]:
            leads = list(Lead.objects.filter(opportunity__gte=75)[:opts["limit"]])
            if not leads:
                self.stdout.write(self.style.WARNING(
                    "  No leads at opportunity 75+. Run batch_audit first."))
                return
        else:
            raise CommandError("Pick one: --url, --lead or --hot.")

        for lead in leads:
            label = lead.business_name or lead.website
            self.stdout.write(f"\n  Building preview for {label} ...")
            try:
                preview = build_preview(lead)
            except Exception as exc:
                self.stderr.write(self.style.ERROR(
                    f"  Failed: {exc.__class__.__name__}: {exc}"))
                continue

            self.stdout.write(self.style.SUCCESS(
                f"  {preview.business_name}\n"
                f"    headline: {preview.headline}\n"
                f"    sub:      {preview.subheadline}\n"
                f"    cta:      {preview.cta_label}\n"
                f"    palette:  {preview.industry}\n"
                f"    link:     {opts['base'].rstrip('/')}/p/{preview.slug}/"
            ))
            if not preview.hero_image:
                self.stdout.write(self.style.WARNING(
                    "    No usable photo found on their site — the hero will "
                    "fall back to a solid block. Worth adding one by hand."
                ))
