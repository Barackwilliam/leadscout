import io
import zipfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from . import lead_pipeline, outreach, pipeline_actions, sites
from .models import Lead, LeadSite, Outreach, PipelineState, SiteTemplate

AI_PAGE = ("<!DOCTYPE html><html><head><title>{{jina}}</title><style>body{color:{{rangi}}}"
           + "x" * 3000 + "</style></head><body onload=\"alert(1)\"><h1>{{jina}}</h1>"
           "<script>alert(2)</script><a href=\"javascript:alert(3)\">a</a>"
           "<iframe src=\"https://evil.example\"></iframe>"
           "<a href=\"{{whatsapp_link}}\">WhatsApp</a></body></html>")


def make_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def lead(**kw):
    data = dict(business_name="Liary's Bar", city="Mbeya", phone="0718 078 846",
                industry="hotels", category="guest_house", source=Lead.Source.OSM,
                opportunity=90, latitude=-8.9, longitude=33.45)
    data.update(kw)
    return Lead.objects.create(**data)


@override_settings(PUBLIC_BASE_URL="https://scan.example")
class FillTests(TestCase):
    def test_placeholders_escaped_and_blocks(self):
        v = {"jina": "A & B <b>", "barua_pepe": "", "simu": "0700"}
        out = sites.fill("{{jina}} {{business_name}} {{ simu }} {{nothing}}"
                         "<!--kama:barua_pepe-->E<!--/kama--><!--bila:barua_pepe-->N<!--/bila-->", v)
        self.assertEqual(out, "A &amp; B &lt;b&gt; A &amp; B &lt;b&gt; 0700 {{nothing}}N")

    def test_values_for_lead(self):
        v = sites.values_for(lead())
        self.assertEqual(v["jina"], "Liary's Bar")
        self.assertTrue(v["whatsapp_link"].startswith("https://wa.me/255718078846"))
        self.assertEqual(v["simu_link"], "tel:+255718078846")
        self.assertEqual(v["kitufe"], "Weka chumba")
        self.assertIn("openstreetmap.org/export/embed.html", v["ramani_embed"])


class ZipTests(TestCase):
    def test_folder_stripped_and_index_needed(self):
        files = sites.read_zip(make_zip({"site/index.html": "<h1>{{jina}}</h1>",
                                         "site/css/a.css": "b{}", "__MACOSX/x": "y",
                                         "site/.DS_Store": "z"}))
        self.assertEqual(sorted(p for p, _ in files), ["css/a.css", "index.html"])

    def test_rejects_bad_zips(self):
        with self.assertRaises(sites.TemplateError):
            sites.read_zip(make_zip({"about.html": "x"}))
        with self.assertRaises(sites.TemplateError):
            sites.read_zip(make_zip({"index.html": "x", "../evil.txt": "y"}))
        with self.assertRaises(sites.TemplateError):
            sites.read_zip(b"not a zip")


@override_settings(PUBLIC_BASE_URL="https://scan.example")
class SiteTests(TestCase):
    def setUp(self):
        self.lead = lead()

    def _template(self, groups="hotels"):
        t = SiteTemplate.objects.create(name="Hoteli 1", groups=groups)
        sites.save_files(t, sites.read_zip(make_zip({
            "index.html": "<html><head><title>x</title></head><body><h1>{{jina}}</h1>"
                          "<a href='{{whatsapp_link}}'>W</a></body></html>",
            "css/style.css": "h1{color:red}"})))
        return t

    @mock.patch.dict("os.environ", {"GROQ_API_KEY": ""})
    def test_builtin_when_nothing_else(self):
        site = sites.make_site(self.lead)
        self.assertEqual(site.source, LeadSite.Source.BUILTIN)
        resp = self.client.get(f"/mfano/{site.pk}/")
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Liary&#x27;s Bar", body)
        self.assertIn("https://wa.me/255718078846", body)
        self.assertIn('content="noindex, nofollow"', body)
        self.assertNotIn("{{", body)
        self.assertIn("sandbox", resp["Content-Security-Policy"])
        self.assertNotIn("allow-same-origin", resp["Content-Security-Policy"])
        site.refresh_from_db()
        self.assertEqual(site.view_count, 1)

    def test_template_used_when_it_suits(self):
        t = self._template()
        site = sites.make_site(self.lead)
        self.assertEqual(site.source, LeadSite.Source.TEMPLATE)
        t.refresh_from_db()
        self.assertEqual(t.uses, 1)
        page = self.client.get(f"/mfano/{site.pk}/").content.decode()
        self.assertIn("<h1>Liary&#x27;s Bar</h1>", page)
        self.assertIn('property="og:title"', page)
        css = self.client.get(f"/mfano/{site.pk}/css/style.css")
        self.assertEqual(css.status_code, 200)
        self.assertEqual(css.content, b"h1{color:red}")
        self.assertEqual(self.client.get(f"/mfano/{site.pk}/nope.js").status_code, 404)

    def test_template_for_other_group_not_used(self):
        self._template(groups="food")
        with mock.patch.dict("os.environ", {"GROQ_API_KEY": ""}):
            self.assertEqual(sites.make_site(self.lead).source, LeadSite.Source.BUILTIN)

    @mock.patch.dict("os.environ", {"GROQ_API_KEY": "k"})
    def test_ai_page_cleaned(self):
        with mock.patch("audits.engine.ai_notes._call", return_value="```html\n" + AI_PAGE + "\n```"):
            site = sites.make_site(self.lead, source="ai")
        self.assertEqual(site.source, LeadSite.Source.AI)
        for bad in ("<script", "onload", "javascript:", "<iframe"):
            self.assertNotIn(bad, site.html)
        page = self.client.get(f"/mfano/{site.pk}/").content.decode()
        self.assertIn("<h1>Liary&#x27;s Bar</h1>", page)

    @mock.patch.dict("os.environ", {"GROQ_API_KEY": "k"})
    def test_bad_ai_answer_falls_back(self):
        with mock.patch("audits.engine.ai_notes._call", return_value="Sorry"):
            self.assertEqual(sites.make_site(self.lead, source="ai").source,
                             LeadSite.Source.BUILTIN)

    def test_remake_keeps_link(self):
        with mock.patch.dict("os.environ", {"GROQ_API_KEY": ""}):
            first = sites.make_site(self.lead)
        self._template()
        second = sites.make_site(self.lead, source="template")
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(second.source, LeadSite.Source.TEMPLATE)

    def test_opted_out_hidden(self):
        site = sites.make_site(self.lead, source="builtin")
        Lead.objects.filter(pk=self.lead.pk).update(opted_out=True)
        self.assertEqual(self.client.get(f"/mfano/{site.pk}/").status_code, 404)

    def test_sample_needs_staff(self):
        t = self._template()
        self.assertEqual(self.client.get(f"/kiolezo/{t.pk}/").status_code, 404)
        user = get_user_model().objects.create_user("w", password="p", is_staff=True)
        self.client.force_login(user)
        page = self.client.get(f"/kiolezo/{t.pk}/").content.decode()
        self.assertIn("Mfano Guest House", page)

    @mock.patch.dict("os.environ", {"GROQ_API_KEY": ""})
    def test_draft_links_to_site(self):
        state = PipelineState.load()
        self.lead.status = Lead.Status.AUDITED
        self.lead.save()
        lead_pipeline.draft(state)
        msg = Outreach.objects.get(lead=self.lead)
        self.assertIn("https://scan.example/mfano/", msg.body)
        self.assertIn("You can view it here:", msg.body)
        self.assertEqual(msg.preview_url, sites.site_url(self.lead))

    def test_site_action_redrafts_unsent(self):
        with mock.patch.dict("os.environ", {"GROQ_API_KEY": ""}):
            outreach.make_drafts(self.lead)
        self.assertNotIn("/mfano/", Outreach.objects.get(lead=self.lead).body)
        self._template()
        pipeline_actions.apply(self.lead, "site_template")
        self.assertIn("/mfano/", Outreach.objects.get(lead=self.lead).body)

    def test_site_action_without_template_errors(self):
        with mock.patch.dict("os.environ", {"GROQ_API_KEY": ""}):
            with self.assertRaises(pipeline_actions.ActionError):
                pipeline_actions.apply(self.lead, "site_template")
        self.assertFalse(LeadSite.objects.filter(lead=self.lead).exists())

    @mock.patch.dict("os.environ", {"GROQ_API_KEY": "k"})
    def test_ai_action_runs_in_background(self):
        with mock.patch("audits.pipeline_actions._in_background") as bg, \
                self.captureOnCommitCallbacks(execute=True):
            pipeline_actions.apply(self.lead, "site_ai")
        bg.assert_called_once_with(pipeline_actions.remake_site, self.lead.pk, "ai")
        with mock.patch("audits.engine.ai_notes._call", return_value=AI_PAGE):
            site = pipeline_actions.remake_site(self.lead.pk, "ai")
        self.assertEqual(site.source, LeadSite.Source.AI)


@override_settings(PUBLIC_BASE_URL="https://scan.example")
class AiBudgetTests(TestCase):
    @mock.patch.dict("os.environ", {"GROQ_API_KEY": "k"})
    def test_one_ai_page_per_step(self):
        a = lead(business_name="A Lodge", phone="0718000001", status=Lead.Status.AUDITED)
        b = lead(business_name="B Lodge", phone="0718000002", status=Lead.Status.AUDITED)
        state = PipelineState.load()
        state.site_source = "ai"
        state.save()
        with mock.patch("audits.engine.ai_notes._call", return_value=AI_PAGE):
            lead_pipeline.draft(state)
        self.assertEqual(LeadSite.objects.filter(source="ai").count(), 1)
        self.assertEqual(Outreach.objects.values("lead").distinct().count(), 1)
        with mock.patch("audits.engine.ai_notes._call", return_value=AI_PAGE):
            lead_pipeline.draft(state)
        self.assertEqual(LeadSite.objects.filter(source="ai").count(), 2)

    @mock.patch.dict("os.environ", {"GROQ_API_KEY": "k"})
    def test_auto_uses_builtin_even_for_hot_leads(self):
        hot = lead(business_name="C Lodge", phone="0718000003", status=Lead.Status.AUDITED,
                   opportunity=95)
        with mock.patch("audits.engine.ai_notes._call") as call:
            lead_pipeline.draft(PipelineState.load())
        call.assert_not_called()
        self.assertEqual(hot.site.source, LeadSite.Source.BUILTIN)

    def test_prompt_rules(self):
        self.assertIn("{{kitufe}}, links to {{whatsapp_link}}", sites.AI_SYSTEM)
        self.assertIn("prices (bei)", sites.AI_SYSTEM)


class BuiltinFirstMigrationTests(TestCase):
    def test_unsent_ai_sites_become_builtin(self):
        import importlib
        from django.apps import apps as global_apps
        mig = importlib.import_module("audits.migrations.0008_builtin_first")
        a = lead(business_name="A", phone="0718000011")
        b = lead(business_name="B", phone="0718000012")
        sa = LeadSite.objects.create(lead=a, source="ai", html="<html>x</html>")
        sb = LeadSite.objects.create(lead=b, source="ai", html="<html>y</html>")
        Outreach.objects.create(lead=b, channel="whatsapp", to_address="255718000012",
                                body="x", status="sent")
        mig.ai_sites_to_builtin(global_apps, None)
        sa.refresh_from_db()
        sb.refresh_from_db()
        self.assertEqual((sa.source, sa.html), ("builtin", ""))
        self.assertEqual(sb.source, "ai")


class MoreLeadsTests(TestCase):
    def test_new_cities_known(self):
        from .engine import discovery
        state = PipelineState.load()
        self.assertEqual(len(state.city_list()), 25)
        self.assertTrue(all(c in discovery.CITY_BOXES for c in state.city_list()))
        self.assertEqual(state.discover_per_day, 300)
        self.assertEqual(state.search_every_minutes, 5)

    def test_migration_keeps_hand_edits(self):
        import importlib
        from django.apps import apps as global_apps
        mig = importlib.import_module("audits.migrations.0009_more_leads")
        state = PipelineState.load()
        state.cities = mig.OLD_CITIES
        state.discover_per_day = 40
        state.search_every_minutes = 20     # changed by hand
        state.save()
        mig.raise_limits(global_apps, None)
        state.refresh_from_db()
        self.assertEqual(state.cities, mig.NEW_CITIES)
        self.assertEqual(state.discover_per_day, 300)
        self.assertEqual(state.search_every_minutes, 20)

    def test_overview_shows_search_progress(self):
        from . import pipeline_board
        data = pipeline_board.overview()["pipeline"]
        self.assertGreater(data["search_total"], 1000)
        self.assertEqual(data["search_done"], 0)
        self.assertIn("osm_leads", data)

    @mock.patch.dict("os.environ", {"GROQ_API_KEY": ""})
    def test_builtin_page_has_no_iframe(self):
        site = sites.make_site(lead(), source="builtin")
        page = self.client.get(f"/mfano/{site.pk}/").content.decode()
        self.assertNotIn("<iframe", page)
        self.assertIn('class="map-fake"', page)
