from django.test import TestCase, override_settings

from . import outreach, pipeline_actions, pipeline_board
from .models import Lead, Outreach

KEY = "test-admin-key"


@override_settings(GROQ_API_KEY="", PUBLIC_BASE_URL="https://scan.example")
class NotWhatsappTests(TestCase):
    """William, Dec 28: "namba nyingi sio za WhatsApp"."""

    def _lead(self, **kw):
        data = dict(business_name="Liary's Bar", city="Mbeya", phone="0718078846",
                    status=Lead.Status.AUDITED, opportunity=80, industry="food")
        data.update(kw)
        return Lead.objects.create(**data)

    def test_switch_replaces_whatsapp_draft_with_sms(self):
        lead = self._lead(email="liarys@example.com")
        outreach.make_drafts(lead)
        self.assertEqual(set(lead.outreach.values_list("channel", flat=True)), {"whatsapp", "email"})
        pipeline_actions.apply(lead, "not_whatsapp")
        lead.refresh_from_db()
        self.assertTrue(lead.no_whatsapp)
        self.assertEqual(set(lead.outreach.values_list("channel", flat=True)), {"sms", "email"})
        sms = lead.outreach.get(channel="sms")
        self.assertEqual(sms.to_address, "255718078846")
        self.assertLessEqual(len(sms.body), 320)
        self.assertIn("Reply STOP", sms.body)
        self.assertTrue(outreach.send_link(sms).startswith("sms:+255718078846?body="))
        # Email comes first now; the call script is there.
        report = pipeline_board.lead_report(lead)
        self.assertEqual([m["channel"] for m in report["messages"]], ["email", "sms"])
        self.assertIn("JamiiTek", report["call_script"])
        self.assertTrue(report["no_whatsapp"])

    def test_new_drafts_for_marked_lead_are_sms(self):
        lead = self._lead(no_whatsapp=True)
        outreach.make_drafts(lead)
        self.assertEqual(list(lead.outreach.values_list("channel", flat=True)), ["sms"])

    def test_sent_whatsapp_is_kept(self):
        lead = self._lead()
        outreach.make_drafts(lead)
        lead.outreach.get(channel="whatsapp").mark_sent()
        pipeline_actions.apply(lead, "not_whatsapp")
        self.assertEqual(lead.outreach.filter(channel="whatsapp", status="sent").count(), 1)
        self.assertEqual(lead.outreach.filter(channel="sms").count(), 1)

    def test_opted_out_gets_no_sms(self):
        lead = self._lead(opted_out=True)
        pipeline_actions.apply(lead, "not_whatsapp")
        self.assertFalse(lead.outreach.exists())
