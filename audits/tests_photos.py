"""The business's own photos for its sample site (William, Dec 28 2026)."""
from types import SimpleNamespace
from unittest import mock

from bs4 import BeautifulSoup
from django.test import TestCase

from . import lead_pipeline
from .engine import photos
from .models import Lead, PipelineState
from .pipeline_board import lead_report
from .tests_pipeline import fake_report

PAGE = """
<html><head>
<meta property="og:image" content="/media/hero-rooms.jpg">
</head><body>
<img src="/static/logo.png" alt="Kili Lodge">
<img src="/img/icons/phone.png">
<img src="https://www.facebook.com/tr?id=1">
<img src="/img/pool.jpg" width="1200" height="800" alt="Our pool">
<img src="/img/tiny.jpg" width="40" height="40">
<img src="/img/map.svg">
<img src="/img/loader.gif">
<img data-src="/img/restaurant.webp" src="data:image/gif;base64,R0lG">
<img srcset="/img/garden-400.jpg 400w, /img/garden-1600.jpg 1600w">
<img class="site-logo" src="/img/brand.png">
<div style="background-image: url('/img/beach.jpeg')"></div>
<img src="/img/pool.jpg?v=2">
</body></html>
"""


class FindPhotosTests(TestCase):
    def test_keeps_real_photos_and_drops_logos_icons_and_trackers(self):
        found = photos.find_photos(BeautifulSoup(PAGE, "html.parser"), "https://kili.co.tz/")
        self.assertEqual(found, [
            "https://kili.co.tz/media/hero-rooms.jpg",
            "https://kili.co.tz/img/pool.jpg",
            "https://kili.co.tz/img/restaurant.webp",
            "https://kili.co.tz/img/garden-1600.jpg",
            "https://kili.co.tz/img/beach.jpeg",
        ])

    def test_limit(self):
        html = "".join(f'<img src="/p{i}.jpg">' for i in range(30))
        found = photos.find_photos(BeautifulSoup(html, "html.parser"), "https://a.tz/")
        self.assertEqual(len(found), photos.MAX_PHOTOS)


class LeadPhotosTests(TestCase):
    @mock.patch.object(lead_pipeline, "_fill_contacts_from_site")
    @mock.patch.object(lead_pipeline.engine, "run")
    def test_check_keeps_photos_from_the_scan(self, run, _fill):
        lead = Lead.objects.create(website="https://kili.co.tz", business_name="Kili")
        report = fake_report(lead.website, 40, 80)
        report.photos = ["https://kili.co.tz/img/pool.jpg"]
        run.return_value = report
        lead_pipeline.check(PipelineState.load())
        lead.refresh_from_db()
        self.assertEqual(lead.photos, ["https://kili.co.tz/img/pool.jpg"])
        self.assertEqual(lead_report(lead)["photos"], ["https://kili.co.tz/img/pool.jpg"])

    @mock.patch("audits.engine.fetcher.fetch")
    def test_fill_photos_for_leads_checked_before(self, fetch):
        old = Lead.objects.create(website="https://kili.co.tz", business_name="Kili",
                                  status=Lead.Status.DRAFTED, opportunity=80)
        no_site = Lead.objects.create(business_name="Kiosk", status=Lead.Status.AUDITED)
        fetch.return_value = SimpleNamespace(html=PAGE, url="https://kili.co.tz/")
        self.assertEqual(lead_pipeline.fill_photos(PipelineState.load()), 1)
        old.refresh_from_db()
        no_site.refresh_from_db()
        self.assertEqual(len(old.photos), 5)
        self.assertIsNone(no_site.photos)
        # Looked once; not looked again.
        self.assertEqual(lead_pipeline.fill_photos(PipelineState.load()), 0)

    @mock.patch("audits.engine.fetcher.fetch")
    def test_fill_photos_site_down_means_none(self, fetch):
        from .engine.fetcher import FetchError
        lead = Lead.objects.create(website="https://dead.co.tz", business_name="Dead",
                                   status=Lead.Status.AUDITED)
        fetch.side_effect = FetchError("down")
        lead_pipeline.fill_photos(PipelineState.load())
        lead.refresh_from_db()
        self.assertEqual(lead.photos, [])
        self.assertEqual(lead_report(lead)["photos"], [])
