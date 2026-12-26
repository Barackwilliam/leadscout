from unittest import mock

from django.test import TestCase, override_settings

from . import overture_feed
from .engine import overture
from .models import Lead, OvertureCandidate, PipelineState


def row(i, name="Mama Neema Restaurant", cat="restaurant", phone="+255 754 123 456",
        site=None, country="TZ", city="Dar es Salaam", conf=0.8, brand=None, status="open"):
    return {
        "id": f"ov-{i}", "names": {"primary": name}, "confidence": conf,
        "websites": [site] if site else None, "emails": None, "phones": [phone] if phone else None,
        "brand": brand, "operating_status": status, "basic_category": cat,
        "addresses": [{"freeform": "Kariakoo", "locality": city, "region": None,
                       "country": country, "postcode": None}],
        "bbox": {"xmin": 39.27, "ymin": -6.82, "xmax": 39.27, "ymax": -6.82},
    }


class ToPlaceTests(TestCase):
    def test_keeps_tanzanian_business(self):
        p = overture.to_place(row(1))
        self.assertEqual((p.name, p.group, p.city), ("Mama Neema Restaurant", "food", "Dar es Salaam"))

    def test_drops_what_is_not_a_lead(self):
        self.assertIsNone(overture.to_place(row(1, country="KE")))
        self.assertIsNone(overture.to_place(row(1, brand={"wikidata": "Q1"})))
        self.assertIsNone(overture.to_place(row(1, status="permanently_closed")))
        self.assertIsNone(overture.to_place(row(1, cat="place_of_worship")))
        self.assertIsNone(overture.to_place(row(1, phone=None)))
        self.assertIsNone(overture.to_place(row(1, cat="zzz_unknown")))

    def test_social_page_is_not_a_website(self):
        self.assertEqual(overture.to_place(row(1, site="https://facebook.com/x")).website, "")

    def test_city_aliases(self):
        self.assertEqual(overture.clean_city("dar es salam", None), "Dar es Salaam")
        self.assertEqual(overture.clean_city(None, "ARUSHA"), "Arusha")


class FeedTests(TestCase):
    def setUp(self):
        self.state = PipelineState.load()

    def test_import_stores_candidates_once(self):
        rows = [row(1), row(2, name="Kilimanjaro Lodge", cat="hotel"), row(3, country="UG")]
        with mock.patch.object(overture, "tanzania_rows", return_value=iter(rows)):
            self.assertEqual(overture_feed.import_release("2026-12-16.0"), 2)
        with mock.patch.object(overture, "tanzania_rows", return_value=iter(rows)):
            self.assertEqual(overture_feed.import_release("2026-12-16.0"), 0)
        self.state.refresh_from_db()
        self.assertEqual(self.state.overture_release, "2026-12-16.0")
        self.assertIsNotNone(self.state.overture_imported_at)
        self.assertTrue(OvertureCandidate.objects.get(overture_id="ov-1").has_mobile)

    def test_failed_import_is_noted_and_retried_later(self):
        with mock.patch.object(overture, "latest_release", side_effect=overture.OvertureError("x")):
            overture_feed.import_release()
        self.state.refresh_from_db()
        self.assertIn("import failed", self.state.overture_note)
        self.assertIsNone(self.state.overture_imported_at)

    def _cand(self, i, **kw):
        data = dict(overture_id=f"c{i}", name=f"Biashara {i}", group="food", city="Mwanza",
                    phone="0754000%03d" % i, has_mobile=True, confidence=0.5)
        data.update(kw)
        return OvertureCandidate.objects.create(**data)

    def test_promote_best_first_within_limits(self):
        self._cand(1, has_mobile=False, phone="0222111222", confidence=0.99)
        self._cand(2, confidence=0.6)
        self._cand(3, confidence=0.9)
        self.state.overture_per_step = 2
        self.state.save()
        self.assertEqual(overture_feed.promote(self.state), 2)
        names = set(Lead.objects.values_list("business_name", flat=True))
        self.assertEqual(names, {"Biashara 2", "Biashara 3"})
        lead = Lead.objects.get(business_name="Biashara 3")
        self.assertEqual((lead.source, lead.status, lead.opportunity), ("overture", "audited", 80))
        self.assertEqual(lead.whatsapp, "255754000003")
        self.assertEqual(self.state.discovered_today, 2)

    def test_daily_limit_and_duplicates(self):
        Lead.objects.create(business_name="Biashara 1", city="Mwanza", source=Lead.Source.OSM)
        self._cand(1)
        self._cand(2)
        self.state.discovered_today = self.state.discover_per_day - 1
        self.state.save()
        self.assertEqual(overture_feed.promote(self.state), 1)
        self.assertEqual(Lead.objects.filter(source="overture").count(), 1)
        self.assertTrue(OvertureCandidate.objects.get(overture_id="c1").promoted)

    def test_sites_wait_when_checker_is_busy(self):
        for i in range(15):
            Lead.objects.create(business_name=f"W{i}", website=f"https://w{i}.co.tz",
                                status=Lead.Status.DISCOVERED)
        self._cand(1, website="https://biashara1.co.tz", has_mobile=False, phone="")
        self.assertEqual(overture_feed.promote(self.state), 0)

    def test_no_import_thread_in_tests(self):
        with mock.patch.object(overture_feed, "claim_import") as claim:
            overture_feed.start_import_if_due()
        claim.assert_not_called()

    @override_settings(OVERTURE_AUTOIMPORT=True)
    def test_import_due_once(self):
        with mock.patch("audits.overture_feed.threading.Thread") as thread:
            self.assertTrue(overture_feed.start_import_if_due())
            self.assertFalse(overture_feed.start_import_if_due())   # already running
        thread.return_value.start.assert_called_once()

    def test_overview_shows_overture(self):
        from . import pipeline_board
        self._cand(1)
        data = pipeline_board.overview()["pipeline"]
        self.assertEqual(data["overture_waiting"], 1)
        self.assertIn("Overture", pipeline_board.overview()["attribution"])
