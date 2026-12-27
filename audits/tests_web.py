"""Tests for the public scan.jamiitek.co.tz pages.

    python manage.py test audits
"""

import json
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from audits.models import Audit, Contact, Lead
from audits.web_views import FREE_ISSUES, normalise_whatsapp


def make_audit(n_issues=6, **kw):
    lead = Lead.objects.create(website="https://example.co.tz", business_name="Example")
    findings = [
        {"code": f"c{i}", "bucket": "seo", "severity": "critical" if i == 4 else "minor",
         "penalty": 10 + i, "title": f"Issue {i}", "detail": f"Detail {i}", "fix": f"Fix {i}"}
        for i in range(n_issues)
    ] + [{"code": "fine", "bucket": "seo", "severity": "minor", "penalty": 0,
          "title": "Passed", "detail": "", "fix": ""}]
    defaults = dict(
        lead=lead, requested_url="https://example.co.tz", final_url="https://example.co.tz/",
        ok=True, overall=48, grade="Serious problems", headline="h",
        score_design=60, score_mobile=40, score_speed=55, score_seo=30, score_trust=70,
        findings=findings, outreach_draft="SECRET DRAFT", opportunity=80,
    )
    defaults.update(kw)
    return Audit.objects.create(**defaults)


class HomePageTests(TestCase):
    def test_home_is_static_and_cacheable(self):
        with self.assertNumQueries(0):
            res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("public", res["Cache-Control"])
        self.assertNotIn("Set-Cookie", res.headers)
        self.assertIn("Server-Timing", res.headers)
        html = res.content.decode()
        self.assertNotIn("fonts.googleapis.com", html)
        self.assertIn("Scan my website", html)
        self.assertNotIn('class="ft"', html)  # big JamiiTek footer removed
        self.assertIn('class="slim"', html)
        self.assertIn('href="https://studio.jamiitek.co.tz/"', html)  # Studio button
        # Template comments must never show as page text.
        for leak in ("{#", "#}", "{%", "copied from jamiitek.com"):
            self.assertNotIn(leak, html)

    def test_home_answers_head_for_uptime_monitors(self):
        # UptimeRobot's free plan checks with HEAD; a 405 there reads as "down".
        res = self.client.head("/")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.client.post("/").status_code, 405)

    def test_admin_login_page_renders_without_queries(self):
        with self.assertNumQueries(0):
            res = self.client.get("/admin/login/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("Admin sign in", res.content.decode())
        self.assertNotIn("{#", res.content.decode())


class ScanTests(TestCase):
    def setUp(self):
        cache.clear()

    def post(self, url, body):
        return self.client.post(url, json.dumps(body), content_type="application/json")

    def test_free_scan_shows_only_a_slice(self):
        audit = make_audit()
        with mock.patch("audits.web_views.run_and_store", return_value=audit), \
             mock.patch("audits.web_views.recent_audit", return_value=None):
            res = self.post("/scan/run/", {"url": "example.co.tz"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(len(data["issues"]), FREE_ISSUES)
        self.assertEqual(data["issue_count"], 6)
        self.assertEqual(data["locked_count"], 6 - FREE_ISSUES)
        self.assertEqual(data["issues"][0]["title"], "Issue 4")  # critical first
        for item in data["issues"]:
            self.assertEqual(set(item), {"code", "severity", "title"})
        body = res.content.decode()
        for secret in ("Fix ", "Detail ", "SECRET DRAFT", "opportunity", "summary"):
            self.assertNotIn(secret, body)

    def test_scan_needs_a_url_and_rejects_bots(self):
        self.assertEqual(self.post("/scan/run/", {"url": ""}).status_code, 400)
        self.assertEqual(self.post("/scan/run/", {"url": "a.co.tz", "company": "x"}).status_code, 400)
        self.assertEqual(self.client.get("/scan/run/").status_code, 405)

    def test_unlock_requires_name_and_a_contact(self):
        audit = make_audit()
        self.assertEqual(self.post("/scan/unlock/", {"id": str(audit.id), "email": "a@b.co"}).status_code, 400)
        self.assertEqual(self.post("/scan/unlock/", {"id": str(audit.id), "name": "Asha"}).status_code, 400)
        self.assertEqual(self.post("/scan/unlock/", {"id": str(audit.id), "name": "Asha",
                                                     "whatsapp": "123"}).status_code, 400)
        self.assertEqual(self.post("/scan/unlock/", {"id": "not-a-uuid", "name": "Asha",
                                                     "email": "a@b.co"}).status_code, 404)

    def test_unlock_returns_full_report_and_saves_contact(self):
        audit = make_audit()
        with mock.patch("audits.web_views.ai_notes.write_summary", return_value="Muhtasari"):
            res = self.post("/scan/unlock/", {"id": str(audit.id), "name": "Asha",
                                              "whatsapp": "0712 345 678"})
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertTrue(data["full"])
        self.assertEqual(len(data["issues"]), 6)
        self.assertEqual(data["issues"][0]["fix"], "Fix 4")
        self.assertEqual(data["summary"], "Muhtasari")
        self.assertNotIn("SECRET DRAFT", res.content.decode())

        contact = Contact.objects.get(lead=audit.lead)
        self.assertEqual(contact.whatsapp, "255712345678")
        self.assertEqual(contact.name, "Asha")
        self.assertEqual(contact.confidence, Contact.Confidence.CONFIRMED)

        # Unlocking again with an email adds it to the same contact.
        with mock.patch("audits.web_views.ai_notes.write_summary", return_value="x"):
            self.post("/scan/unlock/", {"id": str(audit.id), "name": "Asha",
                                        "whatsapp": "+255 712 345 678", "email": "asha@example.co.tz"})
        self.assertEqual(Contact.objects.filter(lead=audit.lead).count(), 1)
        self.assertEqual(Contact.objects.get(lead=audit.lead).email, "asha@example.co.tz")

    def test_unlock_refuses_old_scans(self):
        audit = make_audit()
        Audit.objects.filter(id=audit.id).update(created_at=timezone.now() - timedelta(days=2))
        res = self.post("/scan/unlock/", {"id": str(audit.id), "name": "Asha", "email": "a@b.co"})
        self.assertEqual(res.status_code, 404)


class OldApiUnchangedTests(TestCase):
    """JamiiTek's server proxies to /api/scan/; its response must not change."""

    def setUp(self):
        cache.clear()

    def test_api_scan_shape(self):
        audit = make_audit()
        with mock.patch("audits.views.run_and_store", return_value=audit), \
             mock.patch("audits.views.recent_audit", return_value=None):
            res = self.client.post("/api/scan/", {"url": "example.co.tz"}, format="json")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            set(res.json()),
            {"id", "final_url", "page_title", "overall", "grade", "headline", "scores",
             "issues", "summary", "critical_count", "created_at"},
        )


class WhatsappTests(TestCase):
    def test_normalise(self):
        self.assertEqual(normalise_whatsapp("0712 345 678"), "255712345678")
        self.assertEqual(normalise_whatsapp("+255 712-345-678"), "255712345678")
        self.assertEqual(normalise_whatsapp("712345678"), "255712345678")
        self.assertEqual(normalise_whatsapp("00254712345678"), "254712345678")
        self.assertEqual(normalise_whatsapp("12345"), "")
