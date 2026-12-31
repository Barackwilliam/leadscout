import json
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from . import lead_pipeline, outreach, pipeline_actions, studio
from .engine import ai_notes, discovery
from .engine.pipeline import AuditReport
from .models import Audit, Lead, Outreach, PipelineState, PitchPoster

KEY = "test-admin-key"

OSM_PAYLOAD = {"elements": [
    {"type": "node", "id": 1, "lat": -6.8, "lon": 39.2,
     "tags": {"name": "Mama Asha Restaurant", "amenity": "restaurant",
              "phone": "0754 123 456", "addr:street": "Uhuru Street"}},
    {"type": "way", "id": 2, "center": {"lat": -6.81, "lon": 39.21},
     "tags": {"name": "Kilimo Supplies", "shop": "agrarian",
              "website": "kilimosupplies.co.tz", "email": "info@kilimosupplies.co.tz"}},
    {"type": "node", "id": 3, "tags": {"name": "Vodacom Shop", "shop": "mobile_phone",
                                       "phone": "0754000000"}},
    {"type": "node", "id": 4, "tags": {"name": "Chain Cafe", "amenity": "cafe",
                                       "brand": "Chain", "phone": "0754000001"}},
    {"type": "node", "id": 5, "tags": {"name": "Facebook Only Salon", "shop": "hairdresser",
                                       "website": "https://facebook.com/salon"}},
    {"type": "node", "id": 6, "tags": {"name": "No Contact Kiosk", "shop": "kiosk"}},
]}


def fake_report(url, overall=42, opportunity=70, ok=True, error=""):
    report = AuditReport(url=url, requested_url=url, ok=ok, error=error, depth="standard")
    if ok:
        report.scorecard = SimpleNamespace(
            overall=overall, grade="Poor", headline="h", opportunity=opportunity,
            opportunity_label="Hot", critical_count=2,
            scores={"design": 40, "mobile": 30, "speed": 50, "seo": 45, "trust": 40},
            top_issues=[{"title": "No mobile layout"}])
        report.findings = []
    return report


class DiscoveryParseTests(TestCase):
    def test_parse_keeps_contactable_local_businesses(self):
        places = discovery.parse(OSM_PAYLOAD, group="food", city="Dar es Salaam")
        names = {p.name: p for p in places}
        self.assertIn("Mama Asha Restaurant", names)
        self.assertIn("Kilimo Supplies", names)
        self.assertNotIn("Vodacom Shop", names)      # big chain
        self.assertNotIn("Chain Cafe", names)        # has a brand tag
        self.assertEqual(names["Kilimo Supplies"].website, "https://kilimosupplies.co.tz")
        self.assertEqual(names["Kilimo Supplies"].osm_ref, "way/2")
        self.assertEqual(names["Facebook Only Salon"].website, "")   # social page is no site
        self.assertFalse(names["No Contact Kiosk"].contactable)

    def test_tz_mobile(self):
        self.assertEqual(discovery.tz_mobile("0754 123 456"), "255754123456")
        self.assertEqual(discovery.tz_mobile("+255 654 123 456"), "255654123456")
        self.assertEqual(discovery.tz_mobile("754123456"), "255754123456")
        self.assertEqual(discovery.tz_mobile("022 211 1111"), "")      # landline
        self.assertEqual(discovery.tz_mobile("+254 712 345 678"), "")  # Kenya

    def test_plan_walks_every_city_group_and_tile(self):
        steps = discovery.plan(["Dar es Salaam", "Moshi", "Nowhere"], ["food", "bogus"])
        # Dar es Salaam is cut 6x6, Moshi 3x3; one group.
        self.assertEqual(len(steps), 36 + 9)
        self.assertEqual(len({s[2] for s in steps if s[0] == "Dar es Salaam"}), 36)
        query = discovery.build_query("food", steps[0][2])
        self.assertIn("out center tags", query)
        self.assertIn('[~"^(phone|contact:phone', query)


class PipelineStepTests(TestCase):
    def setUp(self):
        self.state = PipelineState.load()

    @mock.patch.object(discovery, "search")
    def test_find_stores_leads_and_respects_daily_limit(self, search):
        search.return_value = discovery.parse(OSM_PAYLOAD, group="food", city="Dar es Salaam")
        self.state.discover_per_day = 2
        self.state.save()
        added = lead_pipeline.find(self.state)
        self.assertEqual(added, 2)
        no_site = Lead.objects.get(osm_ref="node/1")
        self.assertEqual(no_site.status, Lead.Status.AUDITED)
        self.assertEqual(no_site.opportunity, 80)
        self.assertEqual(no_site.source, Lead.Source.OSM)
        self.assertEqual(lead_pipeline.find(self.state), 0)   # limit reached

    @mock.patch.object(discovery, "search")
    def test_find_skips_known_businesses(self, search):
        Lead.objects.create(website="https://kilimosupplies.co.tz", business_name="K")
        search.return_value = discovery.parse(OSM_PAYLOAD, group="food", city="Dar es Salaam")
        lead_pipeline.find(self.state)
        self.assertEqual(Lead.objects.filter(website="https://kilimosupplies.co.tz").count(), 1)
        lead_pipeline.find(self.state)
        self.assertEqual(Lead.objects.filter(osm_ref="node/1").count(), 1)

    @mock.patch.object(lead_pipeline, "_fill_contacts_from_site")
    @mock.patch.object(lead_pipeline.engine, "run")
    def test_check_sorts_sites(self, run, _fill):
        weak = Lead.objects.create(website="https://weak.co.tz", business_name="Weak")
        good = Lead.objects.create(website="https://good.co.tz", business_name="Good")
        dead = Lead.objects.create(website="https://dead.co.tz", business_name="Dead")
        reports = {
            weak.website: fake_report(weak.website, 40, 80),
            good.website: fake_report(good.website, 92, 10),
            dead.website: fake_report(dead.website, ok=False, error="Could not connect"),
        }
        run.side_effect = lambda url, **kw: reports[url]
        self.assertEqual(lead_pipeline.check(self.state), 3)
        weak.refresh_from_db(); good.refresh_from_db(); dead.refresh_from_db()
        self.assertEqual(weak.status, Lead.Status.AUDITED)
        self.assertEqual(weak.latest_score, 40)
        self.assertEqual(good.status, Lead.Status.REJECTED)
        self.assertEqual(dead.status, Lead.Status.AUDITED)
        self.assertEqual(dead.opportunity, 75)
        self.assertEqual(Audit.objects.count(), 3)

    @override_settings(GROQ_API_KEY="")
    @mock.patch.dict("os.environ", {"GROQ_API_KEY": ""})
    def test_draft_makes_whatsapp_and_email_with_opt_out(self):
        lead = Lead.objects.create(business_name="Mama Asha", city="Dar es Salaam",
                                   phone="0754 123 456", email="mama@example.com",
                                   status=Lead.Status.AUDITED, opportunity=80, industry="food")
        silent = Lead.objects.create(business_name="Silent", phone="022 211 1111",
                                     status=Lead.Status.AUDITED, opportunity=80,
                                     osm_ref="node/9")
        made = lead_pipeline.draft(self.state)
        self.assertEqual(made, 2)
        lead.refresh_from_db()
        self.assertEqual(lead.status, Lead.Status.DRAFTED)
        wa = lead.outreach.get(channel=Outreach.Channel.WHATSAPP)
        self.assertEqual(wa.to_address, "255754123456")
        self.assertIn("Mama Asha", wa.body)
        self.assertIn("reply STOP", wa.body)
        self.assertTrue(outreach.send_link(wa).startswith("https://wa.me/255754123456?text="))
        mail = lead.outreach.get(channel=Outreach.Channel.EMAIL)
        self.assertTrue(outreach.send_link(mail).startswith("mailto:mama@example.com?subject="))
        self.assertIn("info@jamiitek.com", mail.body)
        silent.refresh_from_db()
        self.assertEqual(silent.pipeline_note, lead_pipeline.NO_CONTACT_NOTE)
        self.assertEqual(lead_pipeline.draft(self.state), 0)   # nothing left to draft

    def test_lock_allows_one_step_at_a_time(self):
        self.assertTrue(lead_pipeline.claim())
        self.assertFalse(lead_pipeline.claim(force=True))
        lead_pipeline.release("done")
        self.assertFalse(lead_pipeline.claim())               # not due yet
        self.assertTrue(lead_pipeline.claim(force=True))

    def test_disabled_pipeline_does_not_run(self):
        self.state.enabled = False
        self.state.save()
        self.assertEqual(lead_pipeline.run_step(), "")

    @mock.patch.object(discovery, "search", side_effect=discovery.DiscoveryError("HTTP 504"))
    def test_step_records_errors_and_releases_lock(self, _search):
        summary = lead_pipeline.run_step(force=True)
        self.assertIn("found 0", summary)
        state = PipelineState.load()
        self.assertIsNone(state.locked_until)
        self.assertIn("map search failed", state.last_error)


class ActionTests(TestCase):
    def setUp(self):
        self.lead = Lead.objects.create(business_name="Shop", status=Lead.Status.DRAFTED,
                                        phone="0754123456", opportunity=80)
        self.msg = Outreach.objects.create(lead=self.lead, channel="whatsapp",
                                           to_address="255754123456", body="hi")

    def test_sent_then_replied_then_won(self):
        pipeline_actions.apply(self.lead, "sent", outreach_id=self.msg.pk)
        self.msg.refresh_from_db()
        self.assertEqual(self.msg.status, Outreach.Status.SENT)
        self.assertEqual(self.lead.status, Lead.Status.CONTACTED)
        pipeline_actions.apply(self.lead, "replied")
        self.assertEqual(Lead.objects.get(pk=self.lead.pk).status, Lead.Status.REPLIED)
        pipeline_actions.apply(self.lead, "won")
        self.assertEqual(Lead.objects.get(pk=self.lead.pk).status, Lead.Status.WON)

    def test_opt_out_removes_drafts_and_blocks_new_ones(self):
        pipeline_actions.apply(self.lead, "opt_out")
        self.lead.refresh_from_db()
        self.assertTrue(self.lead.opted_out)
        self.assertFalse(self.lead.outreach.exists())
        self.assertEqual(outreach.make_drafts(self.lead), [])
        with self.assertRaises(pipeline_actions.ActionError):
            pipeline_actions.apply(self.lead, "redraft")

    def test_sent_needs_a_message(self):
        with self.assertRaises(pipeline_actions.ActionError):
            pipeline_actions.apply(self.lead, "sent")


@override_settings(JAMIITEK_ADMIN_KEY=KEY)
class PipelineApiTests(TestCase):
    def setUp(self):
        self.lead = Lead.objects.create(business_name="Shop", status=Lead.Status.DRAFTED,
                                        phone="0754123456", opportunity=80, city="Arusha")
        self.msg = Outreach.objects.create(lead=self.lead, channel="whatsapp",
                                           to_address="255754123456", body="Habari")

    def test_needs_key(self):
        self.assertEqual(self.client.get(reverse("admin-pipeline")).status_code, 403)

    @override_settings(JAMIITEK_ADMIN_KEY="")
    def test_hidden_without_key_setting(self):
        self.assertEqual(self.client.get(reverse("admin-pipeline"),
                                         HTTP_X_ADMIN_KEY="x").status_code, 404)

    def test_overview_and_report(self):
        data = self.client.get(reverse("admin-pipeline"), HTTP_X_ADMIN_KEY=KEY).json()
        drafted = next(s for s in data["stages"] if s["key"] == "drafted")
        self.assertEqual(drafted["count"], 1)
        card = drafted["leads"][0]
        self.assertTrue(card["messages"][0]["send_link"].startswith("https://wa.me/"))
        report = self.client.get(reverse("admin-lead", args=[self.lead.pk]),
                                 HTTP_X_ADMIN_KEY=KEY).json()
        self.assertEqual(report["business_name"], "Shop")
        self.assertIn("won", report["actions"])

    def test_action(self):
        resp = self.client.post(reverse("admin-lead-action", args=[self.lead.pk]),
                                data=json.dumps({"action": "sent", "outreach_id": self.msg.pk}),
                                content_type="application/json", HTTP_X_ADMIN_KEY=KEY)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["status"], Lead.Status.CONTACTED)
        bad = self.client.post(reverse("admin-lead-action", args=[self.lead.pk]),
                               data=json.dumps({"action": "explode"}),
                               content_type="application/json", HTTP_X_ADMIN_KEY=KEY)
        self.assertEqual(bad.status_code, 400)

    @mock.patch.object(lead_pipeline, "start_now")
    def test_run_now(self, start_now):
        resp = self.client.post(reverse("admin-pipeline-run"), HTTP_X_ADMIN_KEY=KEY)
        self.assertEqual(resp.status_code, 202)
        start_now.assert_called_once()


class AdminBoardTests(TestCase):
    def test_board_renders_for_staff(self):
        user = get_user_model().objects.create_superuser("w", "w@example.com", "pw-123456!")
        self.client.force_login(user)
        lead = Lead.objects.create(business_name="Duka", status=Lead.Status.DRAFTED, opportunity=80)
        Outreach.objects.create(lead=lead, channel="whatsapp", to_address="255754123456", body="Habari")
        resp = self.client.get(reverse("admin:audits_lead_board"))
        self.assertContains(resp, "Duka")
        self.assertContains(resp, "https://wa.me/255754123456")
        resp = self.client.post(reverse("admin:audits_lead_act", args=[lead.pk]),
                                {"action": "skip"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Lead.objects.get(pk=lead.pk).status, Lead.Status.REJECTED)


@override_settings(STUDIO_PITCH_URL="https://studio.example", STUDIO_PITCH_KEY="k")
class StudioPosterTests(TestCase):
    @mock.patch("audits.studio.requests.post")
    def test_poster_is_stored_and_served(self, post):
        post.return_value = SimpleNamespace(status_code=200, content=b"\xff\xd8jpeg",
                                            headers={"Content-Type": "image/jpeg"})
        lead = Lead.objects.create(business_name="Hoteli Nzuri", whatsapp="255754123456",
                                   industry="hotels", city="Moshi")
        poster = studio.make_poster(lead)
        self.assertIsNotNone(poster)
        sent = post.call_args.kwargs["json"]
        self.assertEqual(sent["template"], "pitch")
        self.assertEqual(sent["business_name"], "Hoteli Nzuri")
        self.assertEqual(sent["phone"], "0754 123 456")
        self.assertEqual(sent["city"], "Moshi")
        self.assertEqual(post.call_args.kwargs["headers"]["X-Pitch-Key"], "k")
        resp = self.client.get(reverse("pitch-poster", args=[poster.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content, b"\xff\xd8jpeg")
        self.assertEqual(PitchPoster.objects.count(), 1)


class GroqFallbackTests(TestCase):
    @mock.patch.dict("os.environ", {"GROQ_API_KEY": "x", "GROQ_MODEL": "llama-3.3-70b-versatile"})
    @mock.patch("audits.engine.ai_notes.requests.post")
    def test_retired_model_falls_back(self, post):
        gone = SimpleNamespace(status_code=400, text='{"error":{"code":"model_decommissioned"}}')
        ok = SimpleNamespace(status_code=200, text="",
                             json=lambda: {"choices": [{"message": {"content": " Sawa "}}]})
        post.side_effect = [gone, ok]
        self.assertEqual(ai_notes._call([{"role": "user", "content": "hi"}]), "Sawa")
        second = post.call_args_list[1].kwargs["json"]
        self.assertEqual(second["model"], ai_notes.FALLBACK_MODEL)
        self.assertEqual(second["reasoning_effort"], "low")


class FixesAfterFirstRunTests(TestCase):
    """Dec 26 2026: duplicates, Overpass 429 and JamiiTek's own sites."""

    def setUp(self):
        self.state = PipelineState.load()

    def _payload(self, *elements):
        return {"elements": list(elements)}

    @mock.patch.object(discovery, "search")
    def test_same_business_mapped_twice_is_one_lead(self, search):
        twice = self._payload(
            {"type": "node", "id": 11, "tags": {"name": "Liary's Bar And Guest House",
                                                 "amenity": "bar", "phone": "0718078846"}},
            {"type": "way", "id": 12, "tags": {"name": "Liary's Bar and Guest House",
                                                "amenity": "bar", "phone": "0718078846",
                                                "email": "liary@example.com"}},
        )
        search.return_value = discovery.parse(twice, group="food", city="Mbeya")
        self.assertEqual(lead_pipeline.find(self.state), 1)
        lead = Lead.objects.get()
        self.assertEqual(lead.email, "liary@example.com")   # contact copied, not a new lead

    @mock.patch.object(discovery, "search", side_effect=discovery.DiscoveryError("HTTP 429"))
    def test_refused_search_backs_off_and_retries_same_tile(self, search):
        cursor = self.state.cursor
        with self.assertRaises(discovery.DiscoveryError):
            lead_pipeline.find(self.state)
        self.state.refresh_from_db()
        self.assertEqual(self.state.cursor, cursor)
        self.assertIsNotNone(self.state.next_search_at)
        self.assertEqual(lead_pipeline.find(self.state), 0)   # paused, no new request
        self.assertEqual(search.call_count, 1)

    @mock.patch.object(discovery, "search")
    def test_searches_are_spaced_out(self, search):
        search.return_value = []
        lead_pipeline.find(self.state)
        lead_pipeline.find(self.state)
        self.assertEqual(search.call_count, 1)

    def test_skip_list_matches_subdomains(self):
        self.assertTrue(self.state.is_skipped("https://www.sakinah.co.tz/"))
        self.assertTrue(self.state.is_skipped("https://admin.jamiitek.com/x"))
        self.assertFalse(self.state.is_skipped("https://notjamiitek.com/"))

    @mock.patch.object(discovery, "search")
    def test_client_sites_are_not_stored(self, search):
        search.return_value = discovery.parse(self._payload(
            {"type": "node", "id": 21, "tags": {"name": "Sakinah", "office": "company",
                                                 "website": "https://sakinah.co.tz"}}),
            group="offices", city="Dar es Salaam")
        self.assertEqual(lead_pipeline.find(self.state), 0)

    @override_settings(GROQ_API_KEY="")
    def test_client_site_never_drafted(self):
        lead = Lead.objects.create(website="https://www.zanzibarafterdark.com/", business_name="ZAD",
                                   status=Lead.Status.AUDITED, opportunity=90, email="a@example.com")
        self.assertEqual(lead_pipeline.draft(self.state), 0)
        lead.refresh_from_db()
        self.assertEqual(lead.status, Lead.Status.REJECTED)
        self.assertFalse(lead.outreach.exists())

    def test_low_value_checked_sites_sit_under_closed(self):
        from . import pipeline_board
        Lead.objects.create(website="https://fine.co.tz", business_name="Fine",
                            status=Lead.Status.AUDITED, opportunity=10)
        Lead.objects.create(business_name="Hot", status=Lead.Status.AUDITED, opportunity=80)
        stages = {s["key"]: s for s in pipeline_board.overview()["stages"]}
        self.assertEqual(stages["report"]["count"], 1)
        self.assertEqual(stages["closed"]["count"], 1)
        self.assertEqual(stages["closed"]["leads"][0]["stage"], "closed")


class CleanupMigrationTests(TestCase):
    def test_cleanup_merges_duplicates_and_closes_client_sites(self):
        import importlib
        from django.apps import apps as global_apps
        mod = importlib.import_module("audits.migrations.0005_clean_duplicates_and_own_sites")
        keep = Lead.objects.create(business_name="Liary's Bar", city="Mbeya", source="osm",
                                   osm_ref="node/1", status=Lead.Status.DRAFTED, phone="0718078846")
        dup = Lead.objects.create(business_name="Liary's  Bar", city="Mbeya", source="osm",
                                  osm_ref="node/2", status=Lead.Status.DRAFTED,
                                  email="liary@example.com")
        Outreach.objects.create(lead=keep, channel="whatsapp", body="x", to_address="255718078846")
        Outreach.objects.create(lead=dup, channel="email", body="x", to_address="liary@example.com")
        sent_dup = Lead.objects.create(business_name="Liary's Bar", city="Mbeya", source="osm",
                                       osm_ref="node/3", status=Lead.Status.CONTACTED)
        Outreach.objects.create(lead=sent_dup, channel="whatsapp", body="x", status="sent")
        client = Lead.objects.create(website="https://sakinah.co.tz/", business_name="Sakinah",
                                     status=Lead.Status.AUDITED, opportunity=12)
        mod.clean(global_apps, None)
        keep.refresh_from_db(); dup.refresh_from_db(); sent_dup.refresh_from_db(); client.refresh_from_db()
        self.assertEqual(keep.status, Lead.Status.DRAFTED)
        self.assertEqual(keep.email, "liary@example.com")
        self.assertEqual(dup.status, Lead.Status.REJECTED)
        self.assertFalse(dup.outreach.exists())
        self.assertEqual(sent_dup.status, Lead.Status.CONTACTED)     # already messaged: untouched
        self.assertEqual(client.status, Lead.Status.REJECTED)


class PremiumMessageTests(TestCase):
    """Dec 26 2026: one clear message shape, with the poster link when there is one."""

    @override_settings(OUTREACH_SENDER_NAME="", STUDIO_PITCH_URL="", STUDIO_PITCH_KEY="")
    def test_no_site_message_shape(self):
        lead = Lead.objects.create(business_name="Liary's Bar And Guest House", city="Mbeya",
                                   category="bar", industry="food", phone="0718078846",
                                   status=Lead.Status.AUDITED, opportunity=80)
        body = outreach.draft_body(lead)
        self.assertTrue(body.startswith("Hello, Liary's Bar And Guest House!"))
        self.assertIn("My name is William from JamiiTek, based in Dar es Salaam", body)
        self.assertIn("on online maps in Mbeya", body)
        self.assertNotIn("Google Maps", body)      # the leads come from OSM / Overture
        self.assertIn('"guest houses in Mbeya"', body)   # the name says it takes guests
        self.assertEqual(outreach.category_label(lead), "Nyumba ya wageni")
        self.assertIn("• WhatsApp and call buttons", body)
        self.assertIn("simply reply *YES*", body)
        self.assertIn("WhatsApp: 0750 910 158 · jamiitek.com", body)
        self.assertTrue(body.endswith("just reply STOP."))
        self.assertNotIn("/pitch/", body)          # no poster yet: no link

    def test_poster_link_goes_in_the_message(self):
        lead = Lead.objects.create(business_name="Kili Cottages Moshi", city="Moshi",
                                   category="hotel", industry="hotels", whatsapp="255766266644",
                                   email="kili@example.com", status=Lead.Status.AUDITED,
                                   opportunity=80)
        poster = PitchPoster.objects.create(lead=lead, image=b"x")
        made = outreach.make_drafts(lead)
        self.assertEqual(len(made), 2)
        wa = lead.outreach.get(channel="whatsapp")
        self.assertIn(f"/pitch/{poster.pk}.jpg", wa.body)
        self.assertIn("how your business could look online", wa.body)
        self.assertEqual(wa.preview_url.split("/")[-1], f"{poster.pk}.jpg")
        mail = lead.outreach.get(channel="email")
        self.assertTrue(mail.body.startswith("Hello Kili Cottages Moshi,"))
        self.assertIn("simply reply YES and", mail.body)   # no WhatsApp stars in email
        self.assertEqual(mail.subject, "Kili Cottages Moshi: a free sample website for your business")

    @override_settings(STUDIO_PITCH_URL="https://studio.example", STUDIO_PITCH_KEY="k")
    @mock.patch("audits.studio.requests.post")
    def test_hot_lead_gets_poster_before_draft(self, post):
        post.return_value = SimpleNamespace(status_code=200, content=b"\xff\xd8jpeg",
                                            headers={"Content-Type": "image/jpeg"})
        lead = Lead.objects.create(business_name="Hoteli", city="Arusha", industry="hotels",
                                   phone="0754123456", status=Lead.Status.AUDITED, opportunity=80)
        with mock.patch.dict("os.environ", {"GROQ_API_KEY": ""}):
            lead_pipeline.draft(PipelineState.load())
        wa = lead.outreach.get()
        self.assertTrue(PitchPoster.objects.filter(lead=lead).exists())
        # The message links to the sample site; its preview card shows the poster.
        self.assertIn("/mfano/", wa.body)

    def test_redo_migration_rebuilds_unsent_drafts_only(self):
        import importlib
        from django.apps import apps as global_apps
        mod = importlib.import_module("audits.migrations.0006_redo_drafts_and_posters")
        old = Lead.objects.create(business_name="Old", status=Lead.Status.DRAFTED, opportunity=80)
        Outreach.objects.create(lead=old, channel="whatsapp", body="old text")
        PitchPoster.objects.create(lead=old, image=b"x")
        sent = Lead.objects.create(business_name="Sent", status=Lead.Status.CONTACTED, opportunity=80)
        Outreach.objects.create(lead=sent, channel="whatsapp", body="t", status="sent")
        PitchPoster.objects.create(lead=sent, image=b"x")
        mod.redo(global_apps, None)
        old.refresh_from_db()
        self.assertEqual(old.status, Lead.Status.AUDITED)
        self.assertFalse(old.outreach.exists())
        self.assertFalse(PitchPoster.objects.filter(lead=old).exists())
        self.assertTrue(PitchPoster.objects.filter(lead=sent).exists())
        self.assertEqual(sent.outreach.count(), 1)
