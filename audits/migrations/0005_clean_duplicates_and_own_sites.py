"""One-off clean-up after the first live run (Dec 26 2026).

- The same business mapped more than once on OpenStreetMap became several
  leads, each with its own draft. Keep the oldest, copy any contact detail it
  lacks from the others, and close the rest with their unsent drafts removed.
- JamiiTek's own sites and clients (PipelineState.skip_domains) are closed so
  they never get a draft.

Leads with a message already marked sent are never touched.
"""
import re
from urllib.parse import urlparse

from django.db import migrations

DUPLICATE_NOTE = "Nakala ya lead nyingine"
SKIPPED_NOTE = "Tovuti ya JamiiTek au mteja wetu"


def _key(name):
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def _host(url):
    return (urlparse(url or "").hostname or "").lower().removeprefix("www.")


def clean(apps, schema_editor):
    Lead = apps.get_model("audits", "Lead")
    Outreach = apps.get_model("audits", "Outreach")
    PipelineState = apps.get_model("audits", "PipelineState")
    from audits.models import DEFAULT_SKIP_DOMAINS

    state = PipelineState.objects.filter(pk=1).first()
    raw = state.skip_domains if state and state.skip_domains else DEFAULT_SKIP_DOMAINS
    skip = [d.strip().lower().removeprefix("www.") for d in raw.split(",") if d.strip()]

    def untouched(lead):
        return not Outreach.objects.filter(lead=lead).exclude(status="draft").exists()

    def close(lead, note):
        Outreach.objects.filter(lead=lead, status="draft").delete()
        lead.status = "rejected"
        lead.pipeline_note = note
        lead.save(update_fields=["status", "pipeline_note"])

    groups = {}
    for lead in Lead.objects.filter(source="osm").order_by("created_at"):
        groups.setdefault((_key(lead.business_name), (lead.city or "").lower()), []).append(lead)
    for (key, _city), leads in groups.items():
        if not key or len(leads) < 2:
            continue
        keeper, others = leads[0], leads[1:]
        for other in others:
            if not untouched(other):
                continue
            for field in ("phone", "whatsapp", "email"):
                if not getattr(keeper, field) and getattr(other, field):
                    setattr(keeper, field, getattr(other, field))
            close(other, DUPLICATE_NOTE)
        keeper.save(update_fields=["phone", "whatsapp", "email"])

    for lead in Lead.objects.exclude(website=""):
        host = _host(lead.website)
        if host and any(host == d or host.endswith("." + d) for d in skip) and untouched(lead):
            close(lead, SKIPPED_NOTE)


class Migration(migrations.Migration):

    dependencies = [
        ("audits", "0004_pipeline_fixes"),
    ]

    operations = [
        migrations.RunPython(clean, migrations.RunPython.noop),
    ]
