"""Dec 26 2026, William: better messages and a premium poster.

Remove the old sample posters and the unsent drafts so the pipeline makes
them again with the new poster and the new message layout. Leads with a
message already marked sent are never touched.
"""
from django.db import migrations


def redo(apps, schema_editor):
    Lead = apps.get_model("audits", "Lead")
    Outreach = apps.get_model("audits", "Outreach")
    PitchPoster = apps.get_model("audits", "PitchPoster")
    for lead in Lead.objects.filter(status="drafted"):
        if Outreach.objects.filter(lead=lead).exclude(status="draft").exists():
            continue
        Outreach.objects.filter(lead=lead, status="draft").delete()
        PitchPoster.objects.filter(lead=lead).delete()
        lead.status = "audited"
        lead.save(update_fields=["status"])
    # Posters of leads that were never drafted (old design) go too.
    PitchPoster.objects.exclude(lead__status__in=["contacted", "replied", "negotiating", "won"]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("audits", "0005_clean_duplicates_and_own_sites"),
    ]

    operations = [
        migrations.RunPython(redo, migrations.RunPython.noop),
    ]
