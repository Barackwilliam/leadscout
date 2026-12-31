"""Dec 31 2026, William: "weka tu ujumbe uwe kingereza na uwe wa namna hii".

Remove the unsent Kiswahili drafts so the pipeline writes them again in
English. Leads with any message already sent, replied or bounced are never
touched, and nothing is sent: the new drafts wait in Manage as before.
"""
from django.db import migrations


def redo(apps, schema_editor):
    Lead = apps.get_model("audits", "Lead")
    Outreach = apps.get_model("audits", "Outreach")
    for lead in Lead.objects.filter(status="drafted"):
        if Outreach.objects.filter(lead=lead).exclude(status="draft").exists():
            continue
        Outreach.objects.filter(lead=lead, status="draft").delete()
        lead.status = "audited"
        lead.save(update_fields=["status"])


class Migration(migrations.Migration):

    dependencies = [
        ("audits", "0014_lead_photos"),
    ]

    operations = [
        migrations.RunPython(redo, migrations.RunPython.noop),
    ]
