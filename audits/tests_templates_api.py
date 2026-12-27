import io
import zipfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from .models import Lead, LeadSite, SiteTemplate

KEY = "test-admin-key"
H = {"HTTP_X_ADMIN_KEY": KEY}


def zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def upload(files=None):
    return SimpleUploadedFile("t.zip", zip_bytes(files or {"index.html": "<h1>{{jina}}</h1>"}),
                              content_type="application/zip")


@override_settings(JAMIITEK_ADMIN_KEY=KEY, PUBLIC_BASE_URL="https://scan.example")
class TemplatesApiTests(TestCase):
    def test_key_needed(self):
        self.assertEqual(self.client.get("/api/admin/templates/").status_code, 403)

    def test_create_list_change_delete(self):
        r = self.client.post("/api/admin/templates/",
                             {"name": "Hoteli", "groups": "hotels, food", "zip": upload()}, **H)
        self.assertEqual(r.status_code, 201, r.content)
        tid = r.json()["id"]
        self.assertEqual(r.json()["groups"], "hotels,food")
        self.assertEqual(r.json()["files"], 1)
        self.assertEqual(r.json()["sample_url"], f"https://scan.example/kiolezo/{tid}/")
        listed = self.client.get("/api/admin/templates/", **H).json()
        self.assertEqual([t["name"] for t in listed["templates"]], ["Hoteli"])
        self.assertIn("shops", listed["groups"])

        r = self.client.post(f"/api/admin/templates/{tid}/",
                             {"active": "0", "zip": upload({"site/index.html": "x", "site/a.css": "y"})}, **H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.json()["active"], r.json()["files"], r.json()["name"]), (False, 2, "Hoteli"))

        lead = Lead.objects.create(business_name="A", phone="0718000001")
        site = LeadSite.objects.create(lead=lead, source="template", template_id=tid)
        r = self.client.post(f"/api/admin/templates/{tid}/delete/", **H)
        self.assertEqual(r.json(), {"deleted": True})
        site.refresh_from_db()
        self.assertEqual((site.source, site.template_id), ("builtin", None))
        self.assertFalse(SiteTemplate.objects.exists())

    def test_bad_input(self):
        r = self.client.post("/api/admin/templates/", {"name": "X", "zip": upload({"a.html": "x"})}, **H)
        self.assertEqual(r.status_code, 400)
        self.assertIn("index.html", r.json()["error"])
        r = self.client.post("/api/admin/templates/", {"name": "X", "groups": "cars", "zip": upload()}, **H)
        self.assertIn("cars", r.json()["error"])
        r = self.client.post("/api/admin/templates/", {"name": "X"}, **H)
        self.assertIn("zip", r.json()["error"])
        self.assertFalse(SiteTemplate.objects.exists())


@override_settings(JAMIITEK_ADMIN_KEY=KEY, PUBLIC_BASE_URL="https://scan.example")
class LeadOwnSiteTests(TestCase):
    """William, Dec 27: code made for one business goes on its sample site."""

    def test_upload_for_one_lead_only(self):
        lead = Lead.objects.create(business_name="Liary's Bar", phone="0718078846",
                                   industry="food", status="audited", opportunity=80)
        other = Lead.objects.create(business_name="Other Bar", phone="0718000002", industry="food")
        r = self.client.post(f"/api/admin/leads/{lead.pk}/site/",
                             {"zip": upload({"index.html": "<h1>{{jina}} maalum</h1>"})}, **H)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()["site_own"])
        site = LeadSite.objects.get(lead=lead)
        self.assertFalse(site.template.active)
        page = self.client.get(f"/mfano/{site.pk}/")
        self.assertContains(page, "Bar maalum")
        # Not offered to anyone else, not listed with the shared templates.
        from . import sites
        self.assertIsNone(sites.choose_template(other))
        self.assertEqual(self.client.get("/api/admin/templates/", **H).json()["templates"], [])
        # A second upload replaces the code and keeps the same link.
        self.client.post(f"/api/admin/leads/{lead.pk}/site/",
                         {"zip": upload({"index.html": "<h1>toleo 2</h1>"})}, **H)
        self.assertEqual(LeadSite.objects.get(lead=lead).pk, site.pk)
        self.assertEqual(SiteTemplate.objects.count(), 1)
        self.assertContains(self.client.get(f"/mfano/{site.pk}/"), "toleo 2")

    def test_needs_zip(self):
        lead = Lead.objects.create(business_name="A", phone="0718000001")
        r = self.client.post(f"/api/admin/leads/{lead.pk}/site/", {}, **H)
        self.assertEqual(r.status_code, 400)
