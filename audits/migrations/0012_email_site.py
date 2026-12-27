# William, Dec 27: "Rekebisha" - leads listed with no website but with an email
# at their own domain get that domain checked before their message is redone.

from django.db import migrations, models

from audits.email_site import site_from_email

READY = ("audited", "preview_ready", "drafted")


def recheck(apps, schema_editor):
    Lead = apps.get_model("audits", "Lead")
    Outreach = apps.get_model("audits", "Outreach")
    taken = set(Lead.objects.exclude(website="").values_list("website", flat=True))
    for lead in Lead.objects.filter(website="", status__in=READY, opted_out=False).exclude(email=""):
        site = site_from_email(lead.email)
        if not site or site in taken:
            continue
        if Outreach.objects.filter(lead=lead).exclude(status="draft").exists():
            continue        # a message already went out: leave it as it is
        Outreach.objects.filter(lead=lead, status="draft").delete()
        lead.website, lead.website_from_email = site, True
        lead.status, lead.pipeline_note = "discovered", ""
        lead.save(update_fields=["website", "website_from_email", "status", "pipeline_note"])
        taken.add(site)


class Migration(migrations.Migration):

    dependencies = [
        ("audits", "0011_evidence"),
    ]

    operations = [
        migrations.AddField(
            model_name="lead",
            name="website_from_email",
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(recheck, migrations.RunPython.noop),
    ]
