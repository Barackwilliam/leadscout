from django.test import TestCase, override_settings
from django.urls import reverse

from audits.models import Audit, Contact, Lead

KEY = "test-admin-key-123"


@override_settings(JAMIITEK_ADMIN_KEY=KEY)
class AdminSummaryTests(TestCase):
    def setUp(self):
        self.url = reverse("admin-summary")
        lead = Lead.objects.create(business_name="Duka", website="https://duka.example",
                                   latest_score=40, opportunity=80,
                                   source=Lead.Source.SELF_SCAN)
        Contact.objects.create(lead=lead, name="Asha", email="asha@example.com")
        Audit.objects.create(lead=lead, requested_url="https://duka.example", ok=True,
                             overall=40, captured_email="asha@example.com")

    def test_missing_or_wrong_key_is_refused(self):
        self.assertEqual(self.client.get(self.url).status_code, 403)
        r = self.client.get(self.url, HTTP_X_ADMIN_KEY="wrong")
        self.assertEqual(r.status_code, 403)

    @override_settings(JAMIITEK_ADMIN_KEY="")
    def test_no_key_configured_hides_endpoint(self):
        r = self.client.get(self.url, HTTP_X_ADMIN_KEY="anything")
        self.assertEqual(r.status_code, 404)

    def test_summary_with_key(self):
        r = self.client.get(self.url, HTTP_X_ADMIN_KEY=KEY)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["service"], "leadscout")
        self.assertEqual(data["stats"]["leads"], 1)
        self.assertEqual(data["stats"]["hot_leads"], 1)
        self.assertEqual(data["stats"]["contacts"], 1)
        self.assertEqual(data["leads_with_contact"][0]["contacts"][0]["email"], "asha@example.com")
        self.assertTrue(data["recent_audits"][0]["left_contact"])
        self.assertEqual(r["Cache-Control"].count("no-cache") + r["Cache-Control"].count("max-age=0") > 0, True)

    def test_is_read_only(self):
        r = self.client.post(self.url, HTTP_X_ADMIN_KEY=KEY)
        self.assertEqual(r.status_code, 405)
