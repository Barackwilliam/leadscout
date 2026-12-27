"""Tests for photo evidence (a phone screenshot with problems marked on it).

    python manage.py test audits.tests_evidence
"""

import base64
import json
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from audits import evidence_jobs
from audits.engine import evidence as engine
from audits.models import Audit, Evidence
from audits.tests_web import make_audit
from audits.web_views import FREE_MARKS

PIXEL = base64.b64encode(b"RIFF\x00\x00\x00\x00WEBPfake").decode()


def node(top, left=10, w=200, h=100, lh="1-1-IMG"):
    return {"type": "node", "lhId": lh, "path": "1,HTML", "nodeLabel": "img",
            "boundingRect": {"top": top, "left": left, "width": w, "height": h,
                             "bottom": top + h, "right": left + w}}


def lighthouse(**over):
    audits = {
        "largest-contentful-paint": {"numericValue": 6200},
        "total-byte-weight": {"numericValue": 4 * 1024 * 1024},
        "viewport": {"score": 0},
        "largest-contentful-paint-element": {"score": 0, "details": {"type": "list", "items": [
            {"type": "table", "items": [{"node": node(100)}]}]}},
        "image-alt": {"score": 0, "details": {"type": "table", "items": [
            {"node": node(100, lh="page-0-IMG")}, {"node": node(900, lh="1-5-IMG")}]}},
        "uses-responsive-images": {"score": 0.3, "details": {"type": "opportunity", "items": [
            {"node": node(900, lh="1-5-IMG"), "wastedBytes": 300 * 1024}]}},
        "color-contrast": {"score": 0, "details": {"type": "table", "items": [
            {"node": node(1500, w=300, h=20, lh="1-9-P")}]}},
        # A passed check must not be marked.
        "button-name": {"score": 1, "details": {"type": "table", "items": [
            {"node": node(1700, lh="1-10-BUTTON")}]}},
        # The whole page is not a problem you can point at.
        "link-name": {"score": 0, "details": {"type": "table", "items": [
            {"node": node(0, left=0, w=412, h=2000, lh="1-0-BODY")}]}},
    }
    audits.update(over.pop("audits", {}))
    lhr = {
        "lighthouseVersion": "12.8.2",
        "audits": audits,
        "categories": {"performance": {"score": 0.41}, "seo": {"score": 0.9}},
        "fullPageScreenshot": {"screenshot": {"data": "data:image/webp;base64," + PIXEL,
                                              "width": 412, "height": 2000}, "nodes": {}},
    }
    lhr.update(over)
    return {"lighthouseResult": lhr}


class ExtractTests(TestCase):
    def test_marks_group_by_element_and_skip_passed_or_whole_page(self):
        ev = engine.extract(lighthouse())
        self.assertTrue(ev.ok)
        self.assertEqual(ev.mime, "image/webp")
        self.assertEqual((ev.width, ev.height), (412, 2000))
        self.assertEqual(len(ev.marks), 3)  # LCP+alt merged, heavy+alt merged, contrast

        first = ev.marks[0]
        self.assertEqual(first["n"], 1)
        self.assertIn("6.2 seconds", first["captions"][0])
        self.assertIn("missing_alt", first["codes"])
        self.assertAlmostEqual(first["y"], 5.0)
        self.assertAlmostEqual(first["w"], round(100 * 200 / 412, 2))

        heavy = ev.marks[1]
        self.assertIn("300 KB", heavy["captions"][0])
        self.assertEqual(len(heavy["captions"]), 2)

        keys = [n["key"] for n in ev.notes]
        self.assertEqual(keys, ["not_mobile", "slow", "data"])
        self.assertIn("4.0 MB", ev.notes[2]["text"])
        self.assertEqual(ev.metrics["performance"], 41)

    def test_fast_page_does_not_point_at_the_lcp_element(self):
        ev = engine.extract(lighthouse(audits={"largest-contentful-paint": {"numericValue": 1800}}))
        self.assertFalse(any("last big part" in c for m in ev.marks for c in m["captions"]))
        self.assertNotIn("slow", [n["key"] for n in ev.notes])

    def test_bad_responses_fail_softly(self):
        self.assertFalse(engine.extract({}).ok)
        self.assertFalse(engine.extract(lighthouse(runtimeError={"code": "ERRORED_DOCUMENT_REQUEST"})).ok)
        self.assertFalse(engine.extract(lighthouse(fullPageScreenshot={"screenshot": {
            "data": "data:text/html;base64,PGI+", "width": 1, "height": 1}})).ok)

    def test_psi_no_error_code_is_not_a_failure(self):
        self.assertTrue(engine.extract(lighthouse(runtimeError={"code": "NO_ERROR", "message": ""})).ok)

    def test_failure_reason_is_kept(self):
        resp = mock.Mock(status_code=429)
        resp.json.return_value = {"error": {"status": "RESOURCE_EXHAUSTED",
                                            "errors": [{"reason": "rateLimitExceeded"}]}}
        with mock.patch("audits.engine.evidence.requests.get", return_value=resp):
            ev = engine.capture("https://example.co.tz")
        self.assertEqual(ev.error, "PageSpeed returned 429 RESOURCE_EXHAUSTED rateLimitExceeded")

    def test_falls_back_to_the_last_phone_frame(self):
        # A tiny real JPEG header: SOF0 says 206 x 412 pixels.
        jpeg = (b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
                b"\xff\xc0\x00\x11\x08\x01\x9c\x00\xce\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01")
        data = lighthouse(fullPageScreenshot=None,
                          configSettings={"screenEmulation": {"width": 412, "height": 823}})
        data["lighthouseResult"]["audits"]["final-screenshot"] = {"details": {
            "data": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}}
        ev = engine.extract(data)
        self.assertTrue(ev.ok)
        self.assertEqual((ev.width, ev.height), (412, 824))
        # Only spots inside the first screen can be marked.
        self.assertTrue(all(m["y"] < 100 for m in ev.marks))
        self.assertEqual(len(ev.marks), 1)

    def test_no_screenshot_says_so(self):
        ev = engine.extract(lighthouse(fullPageScreenshot=None))
        self.assertFalse(ev.ok)
        self.assertIn("no screenshot", ev.error)

    def test_capture_never_raises(self):
        with mock.patch("audits.engine.evidence.fetch_lighthouse", side_effect=RuntimeError("429")):
            ev = engine.capture("https://example.co.tz")
        self.assertFalse(ev.ok)
        self.assertTrue(ev.error)


class JobTests(TestCase):
    def test_run_stores_photo_and_google_numbers(self):
        audit = make_audit()
        with mock.patch("audits.engine.evidence.fetch_lighthouse", return_value=lighthouse()):
            evidence_jobs.start(audit, background=False)
        ev = Evidence.objects.get(audit=audit)
        self.assertEqual(ev.status, Evidence.Status.READY)
        self.assertTrue(bytes(ev.image).startswith(b"RIFF"))
        self.assertEqual(len(ev.marks), 3)
        audit.refresh_from_db()
        self.assertEqual(audit.pagespeed["lcp_ms"], 6200)

    def test_start_twice_does_not_call_google_twice(self):
        audit = make_audit()
        with mock.patch("audits.engine.evidence.fetch_lighthouse", return_value=lighthouse()) as f:
            evidence_jobs.start(audit, background=False)
            evidence_jobs.start(audit, background=False)
        self.assertEqual(f.call_count, 1)

    def test_failed_photo_is_retried_later_not_at_once(self):
        audit = make_audit()
        with mock.patch("audits.engine.evidence.fetch_lighthouse", side_effect=RuntimeError):
            evidence_jobs.start(audit, background=False)
        self.assertEqual(Evidence.objects.get(audit=audit).status, Evidence.Status.FAILED)
        with mock.patch("audits.engine.evidence.fetch_lighthouse", return_value=lighthouse()) as f:
            evidence_jobs.start(audit, background=False)
            self.assertEqual(f.call_count, 0)
            Evidence.objects.filter(audit=audit).update(finished_at=timezone.now() - timedelta(hours=2))
            evidence_jobs.start(audit, background=False)
            self.assertEqual(f.call_count, 1)
        self.assertEqual(Evidence.objects.get(audit=audit).status, Evidence.Status.READY)

    @override_settings(SCAN_EVIDENCE_ENABLED=False)
    def test_can_be_switched_off(self):
        self.assertIsNone(evidence_jobs.start(make_audit(), background=False))

    def test_background_start_waits_for_commit(self):
        audit = make_audit()
        with mock.patch("audits.evidence_jobs.threading.Thread") as thread, \
             self.captureOnCommitCallbacks(execute=True):
            evidence_jobs.start(audit, background=True)
        thread.assert_called_once()
        thread.return_value.start.assert_called_once()


class EvidenceViewTests(TestCase):
    def setUp(self):
        cache.clear()
        self.audit = make_audit()
        with mock.patch("audits.engine.evidence.fetch_lighthouse", return_value=lighthouse()):
            evidence_jobs.start(self.audit, background=False)
        self.audit = Audit.objects.get(pk=self.audit.pk)

    def post(self, url, body):
        return self.client.post(url, json.dumps(body), content_type="application/json")

    def test_scan_starts_the_photo_and_teaser_hides_locked_captions(self):
        with mock.patch("audits.web_views.run_and_store", return_value=self.audit), \
             mock.patch("audits.web_views.recent_audit", return_value=None), \
             mock.patch("audits.web_views.evidence_jobs.start") as start:
            data = self.post("/scan/run/", {"url": "example.co.tz"}).json()
        start.assert_called_once()
        ev = data["evidence"]
        self.assertEqual(ev["status"], "ready")
        self.assertEqual(ev["image"], f"/scan/evidence/{self.audit.id}/photo")
        self.assertEqual(len(ev["marks"]), 3)
        for m in ev["marks"]:
            self.assertEqual(m["locked"], m["n"] > FREE_MARKS)
            self.assertEqual(bool(m["captions"]), not m["locked"])
        self.assertEqual(len(ev["notes"]), 1)
        self.assertEqual(ev["locked_notes"], 2)
        self.assertNotIn("Hard to read", json.dumps(data))

    def test_unlock_shows_every_caption_and_a_key_for_polling(self):
        with mock.patch("audits.web_views.ai_notes.write_summary", return_value="x"):
            data = self.post("/scan/unlock/", {"id": str(self.audit.id), "name": "Asha",
                                               "email": "asha@example.co.tz"}).json()
        self.assertTrue(all(not m["locked"] for m in data["evidence"]["marks"]))
        self.assertEqual(len(data["evidence"]["notes"]), 3)

        url = f"/scan/evidence/{self.audit.id}/"
        locked = self.client.get(url).json()
        self.assertTrue(locked["marks"][2]["locked"])
        full = self.client.get(url, {"key": data["key"]}).json()
        self.assertFalse(full["marks"][2]["locked"])
        # Another audit's key opens nothing.
        other = Audit.objects.create(requested_url="https://b.co.tz", final_url="https://b.co.tz/", ok=True)
        Evidence.objects.create(audit=other, status="pending")
        self.assertEqual(self.client.get(f"/scan/evidence/{other.id}/", {"key": data["key"]}).json(),
                         {"status": "pending"})
        bad = self.client.get(url, {"key": "nonsense"}).json()
        self.assertTrue(bad["marks"][2]["locked"])

    def test_photo_is_served_and_cached(self):
        res = self.client.get(f"/scan/evidence/{self.audit.id}/photo")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res["Content-Type"], "image/webp")
        self.assertIn("immutable", res["Cache-Control"])
        self.assertTrue(res.content.startswith(b"RIFF"))

    def test_old_or_unknown_audits_are_404(self):
        Audit.objects.filter(id=self.audit.id).update(created_at=timezone.now() - timedelta(days=2))
        self.assertEqual(self.client.get(f"/scan/evidence/{self.audit.id}/").status_code, 404)
        self.assertEqual(self.client.get(f"/scan/evidence/{self.audit.id}/photo").status_code, 404)
        self.assertEqual(self.client.get("/scan/evidence/not-a-uuid/").status_code, 404)

    def test_failed_photo_says_why(self):
        Evidence.objects.filter(audit=self.audit).update(status="failed", error="PageSpeed returned 403")
        self.assertEqual(self.client.get(f"/scan/evidence/{self.audit.id}/").json(),
                         {"status": "failed", "reason": "PageSpeed returned 403"})

    def test_pending_photo_has_no_picture_yet(self):
        Evidence.objects.filter(audit=self.audit).update(status="pending")
        self.assertEqual(self.client.get(f"/scan/evidence/{self.audit.id}/").json(), {"status": "pending"})
        self.assertEqual(self.client.get(f"/scan/evidence/{self.audit.id}/photo").status_code, 404)
