from unittest import mock

from django.test import TestCase

from . import lead_pipeline
from .engine import pipeline, readability
from .engine.fetcher import BROWSER_USER_AGENT, FetchResult
from .models import Lead, PipelineState


def fr(html, url="https://www.example.co.tz/", status=200):
    return FetchResult(url=url, requested_url=url, status_code=status, html=html,
                       is_https=True, ssl_valid=True, elapsed_ms=300, bytes_downloaded=len(html))


YT_SHELL = ("<html><head><title>YouTube</title><meta name='description' content='Enjoy videos'>"
            "</head><body><ytd-app></ytd-app><script>var ytInitialData = "
            + "{\"a\":1}" * 4000 + ";</script></body></html>")
CONSENT = ("<html><head><title>Before you continue to YouTube</title></head><body>"
           "<p>We use cookies and data to deliver services.</p><form><button>Accept all</button>"
           "</form></body></html>")
NORMAL = ("<html><head><title>Mama Asha Restaurant</title></head><body><h1>Mama Asha</h1>"
          + "<p>Chakula kitamu cha Kitanzania kila siku.</p>" * 40 + "</body></html>")
PHONE_PAGE = ("<html><head><title>YouTube</title><meta name='viewport' content='width=device-width'>"
              "</head><body><div id='app'></div><script>" + "x=1;" * 5000 + "</script></body></html>")


class ReadabilityTests(TestCase):
    def test_detects_walls_shells_and_normal_pages(self):
        self.assertEqual(readability.blocked_reason(fr(CONSENT)), "cookie")
        self.assertEqual(readability.blocked_reason(
            fr("<p>hi</p>", url="https://consent.youtube.com/m?continue=x")), "cookie")
        self.assertEqual(readability.blocked_reason(
            fr("<script src='/cdn-cgi/challenge-platform/x.js'></script>")), "robot")
        self.assertTrue(readability.js_built(fr(YT_SHELL)))
        self.assertEqual(readability.blocked_reason(fr(NORMAL)), "")
        self.assertFalse(readability.js_built(fr(NORMAL)))

    def test_js_site_gets_no_invented_problems(self):
        with mock.patch.object(pipeline, "fetch", return_value=fr(YT_SHELL)):
            report = pipeline.run("youtube.com")
        codes = {f.code for f in report.findings}
        self.assertTrue(report.ok and report.limited)
        for false_alarm in ("no_images", "no_contact_method", "empty_page"):
            self.assertNotIn(false_alarm, codes)
        self.assertIn("JavaScript", report.scorecard.headline)

    def test_second_look_as_phone_browser_wins_when_richer(self):
        calls = []

        def fake_fetch(url, **kw):
            calls.append(kw.get("user_agent", ""))
            return fr(CONSENT) if not kw.get("user_agent") else fr(PHONE_PAGE)

        with mock.patch.object(pipeline, "fetch", side_effect=fake_fetch):
            report = pipeline.run("youtube.com")
        self.assertEqual(calls, ["", BROWSER_USER_AGENT])
        self.assertTrue(report.ok)
        self.assertNotIn("no_viewport", {f.code for f in report.findings})

    def test_wall_is_not_scored(self):
        with mock.patch.object(pipeline, "fetch", return_value=fr(CONSENT)):
            report = pipeline.run("youtube.com")
        self.assertFalse(report.ok)
        self.assertEqual(report.blocked, "cookie")
        self.assertIn("cookie", report.error)
        self.assertEqual(report.findings, [])

    def test_normal_page_fetched_once_and_judged_as_before(self):
        with mock.patch.object(pipeline, "fetch", return_value=fr(NORMAL)) as f:
            report = pipeline.run("mamaasha.co.tz")
        self.assertEqual(f.call_count, 1)
        self.assertFalse(report.limited)
        self.assertIn("no_viewport", {x.code for x in report.findings})

    @mock.patch.object(lead_pipeline, "_fill_contacts_from_site")
    def test_walled_lead_is_set_aside(self, _fill):
        lead = Lead.objects.create(business_name="Big Hotel", website="https://bighotel.co.tz/")
        with mock.patch.object(pipeline, "fetch", return_value=fr(CONSENT)):
            lead_pipeline.check(PipelineState.load())
        lead.refresh_from_db()
        self.assertEqual(lead.status, Lead.Status.REJECTED)
        self.assertIn("ilizuia", lead.pipeline_note)


class MobileTwinTests(TestCase):
    def test_desktop_page_pointing_phones_to_mobile_site_is_built_for_phones(self):
        html = ("<html><head><title>YouTube</title><link rel='alternate' "
                "media='only screen and (max-width: 640px)' href='https://m.youtube.com/'>"
                "</head><body>" + "<p>Video za kila aina hapa.</p>" * 40 + "</body></html>")
        with mock.patch.object(pipeline, "fetch", return_value=fr(html)):
            report = pipeline.run("youtube.com")
        self.assertNotIn("no_viewport", {f.code for f in report.findings})
