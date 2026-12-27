from importlib import import_module
from unittest import mock

from django.apps import apps as django_apps
from django.test import TestCase

from . import lead_pipeline, overture_feed
from .email_site import site_from_email
from .models import Lead, OvertureCandidate, Outreach, PipelineState
from .tests_pipeline import fake_report


class SiteFromEmailTests(TestCase):
    def test_own_domain_only(self):
        self.assertEqual(site_from_email("info@ZenjiHotel.com"), "https://zenjihotel.com/")
        self.assertEqual(site_from_email("reservations@holidayinn.co.tz"), "https://holidayinn.co.tz/")
        for free in ("a@gmail.com", "b@yahoo.co.uk", "c@hotmail.com", "", "bad", "x@y"):
            self.assertEqual(site_from_email(free), "", free)


class EmailSiteFlowTests(TestCase):
    def setUp(self):
        self.state = PipelineState.load()

    def test_overture_lead_with_own_domain_is_checked_first(self):
        OvertureCandidate.objects.create(overture_id="z", name="Zenji Hotel", group="hotels",
                                         city="Zanzibar", phone="0774276468", has_mobile=True,
                                         email="info@zenjihotel.com")
        OvertureCandidate.objects.create(overture_id="g", name="Cozy Cafe", group="food",
                                         city="Dar es Salaam", phone="0679947818", has_mobile=True,
                                         email="cozycafetz@gmail.com")
        self.assertEqual(overture_feed.promote(self.state), 2)
        zenji = Lead.objects.get(business_name="Zenji Hotel")
        self.assertEqual((zenji.website, zenji.status, zenji.website_from_email),
                         ("https://zenjihotel.com/", "discovered", True))
        cozy = Lead.objects.get(business_name="Cozy Cafe")
        self.assertEqual((cozy.website, cozy.status), ("", "audited"))

    @mock.patch.object(lead_pipeline, "_fill_contacts_from_site")
    @mock.patch.object(lead_pipeline.engine, "run")
    def test_guessed_site_that_does_not_open_means_no_website(self, run, _fill):
        guess = Lead.objects.create(business_name="Chamu", website="https://chamu.co.tz/",
                                    website_from_email=True, phone="0773163289")
        real = Lead.objects.create(business_name="Real", website="https://real.co.tz/")
        run.side_effect = lambda url, **kw: fake_report(url, ok=False, error="no route")
        lead_pipeline.check(self.state)
        guess.refresh_from_db(); real.refresh_from_db()
        self.assertEqual((guess.website, guess.status, guess.opportunity, guess.pipeline_note),
                         ("", "audited", 80, "Haina tovuti"))
        self.assertEqual((real.website, real.opportunity), ("https://real.co.tz/", 75))


class MigrationTests(TestCase):
    def test_existing_drafts_are_redone_unless_sent(self):
        recheck = import_module("audits.migrations.0012_email_site").recheck
        drafted = Lead.objects.create(business_name="Zenji", email="info@zenjihotel.com",
                                      status="drafted", pipeline_note="Haina tovuti")
        Outreach.objects.create(lead=drafted, channel="email", to_address="info@zenjihotel.com", body="x")
        sent = Lead.objects.create(business_name="Sent", email="a@sentco.co.tz", status="contacted")
        Outreach.objects.create(lead=sent, channel="email", to_address="a@sentco.co.tz", body="x",
                                status="sent")
        sent_draft = Lead.objects.create(business_name="Half", email="a@half.co.tz", status="drafted")
        Outreach.objects.create(lead=sent_draft, channel="email", to_address="a@half.co.tz", body="x",
                                status="sent")
        free = Lead.objects.create(business_name="Free", email="x@gmail.com", status="drafted")
        recheck(django_apps, None)
        drafted.refresh_from_db()
        self.assertEqual((drafted.website, drafted.status, drafted.website_from_email,
                          drafted.outreach.count()),
                         ("https://zenjihotel.com/", "discovered", True, 0))
        for lead in (sent, sent_draft, free):
            lead.refresh_from_db()
            self.assertEqual(lead.website, "")
