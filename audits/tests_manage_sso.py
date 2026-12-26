"""Kuingia admin kwa akaunti ya JamiiTek Manage (Des 26 2026).

William: "account zao za admin niweze kutumia credentials zile zile ninazotumia
kuingia manage kwasababu ni ukurasa wa admin na sio mteja".
"""
import base64
import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import parse_qs, urlparse

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from audits import manage_sso

User = get_user_model()
SECRET = "test-sso-secret"
AUD = "scan"


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def token(state, secret=SECRET, aud=AUD, sub="william", superuser=True, iat=None, ttl=120, **extra):
    """Token kama ile ya Manage (apps/services_sso.py ya repo ya Jamiitek)."""
    iat = int(time.time()) if iat is None else iat
    payload = {"iss": "jamiitek-manage", "aud": aud, "sub": sub, "name": "William Chipindi",
               "superuser": superuser, "state": state, "iat": iat, "exp": iat + ttl,
               "jti": "x", **extra}
    body = _b64(json.dumps(payload).encode())
    sig = hmac.new(secret.encode(), f"v1.{body}".encode(), hashlib.sha256).digest()
    return f"v1.{body}.{_b64(sig)}"


@override_settings(MANAGE_SSO_SECRET=SECRET,
                   MANAGE_SSO_URL="https://www.jamiitek.com/manage/sso/scan/")
class ManageSsoTest(TestCase):
    def begin(self, nxt="/admin/"):
        r = self.client.get("/sso/manage/", {"next": nxt})
        self.assertEqual(r.status_code, 302)
        url = urlparse(r["Location"])
        self.assertEqual((url.scheme, url.netloc, url.path),
                         ("https", "www.jamiitek.com", "/manage/sso/scan/"))
        return parse_qs(url.query)["state"][0]

    def finish(self, tok):
        return self.client.get("/sso/manage/callback/", {"token": tok})

    def test_admin_login_goes_straight_to_manage(self):
        r = self.client.get("/admin/login/?next=/admin/audits/")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "/sso/manage/?next=%2Fadmin%2Faudits%2F")
        # Admin pages send visitors to /admin/login/, so they land on Manage too.
        r = self.client.get("/admin/", follow=True)
        self.assertEqual(r.redirect_chain[-1][0].split("?")[0],
                         "https://www.jamiitek.com/manage/sso/scan/")

    def test_local_form_stays_behind_akiba(self):
        r = self.client.get("/admin/login/?akiba=1&next=/admin/")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Ingia kwa akaunti ya Manage")
        self.assertContains(r, 'name="password"')

    def test_local_password_login_still_works(self):
        User.objects.create_superuser("mmiliki", password="x-" + secrets.token_urlsafe(12))
        u = User.objects.get(username="mmiliki")
        pw = "pw-" + secrets.token_urlsafe(12)
        u.set_password(pw)
        u.save()
        r = self.client.post("/admin/login/?akiba=1&next=/admin/",
                             {"username": "mmiliki", "password": pw, "next": "/admin/"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "/admin/")

    def test_signed_in_admin_skips_manage(self):
        self.finish(token(self.begin()))
        r = self.client.get("/admin/login/")
        self.assertEqual(r.status_code, 302)
        self.assertNotIn("/sso/manage/", r["Location"])

    @override_settings(MANAGE_SSO_SECRET="")
    def test_off_without_secret(self):
        r = self.client.get("/admin/login/")
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Ingia kwa akaunti ya Manage")
        self.assertEqual(self.client.get("/sso/manage/").status_code, 404)
        self.assertEqual(self.client.get("/sso/manage/callback/?token=x").status_code, 404)

    def test_full_flow_logs_in_as_admin(self):
        state = self.begin()
        r = self.finish(token(state))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "/admin/")
        user = User.objects.get(username="manage.william")
        self.assertTrue(user.is_staff and user.is_superuser)
        self.assertFalse(user.has_usable_password())
        self.assertEqual(user.first_name, "William Chipindi")
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)
        self.assertEqual(self.client.get("/admin/").status_code, 200)

    def test_second_login_reuses_account(self):
        self.finish(token(self.begin()))
        self.client.logout()
        self.finish(token(self.begin()))
        self.assertEqual(User.objects.filter(username="manage.william").count(), 1)

    def test_token_is_single_use(self):
        tok = token(self.begin())
        self.finish(tok)
        self.client.logout()
        r = self.finish(tok)
        self.assertEqual(r.status_code, 400)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_wrong_state_is_refused(self):
        self.begin()
        r = self.finish(token("b" * 43))
        self.assertEqual(r.status_code, 400)
        self.assertFalse(User.objects.filter(username="manage.william").exists())

    def test_callback_without_start_is_refused(self):
        self.assertEqual(self.finish(token("c" * 43)).status_code, 400)

    def test_bad_signature_is_refused(self):
        state = self.begin()
        self.assertEqual(self.finish(token(state, secret="wrong")).status_code, 400)
        self.assertFalse(User.objects.filter(username="manage.william").exists())

    def test_tampered_payload_is_refused(self):
        state = self.begin()
        head, body, sig = token(state, sub="william").split(".")
        other = token(state, sub="mgeni").split(".")[1]
        self.assertEqual(self.finish(f"{head}.{other}.{sig}").status_code, 400)

    def test_other_service_token_is_refused(self):
        state = self.begin()
        self.assertEqual(self.finish(token(state, aud="studio")).status_code, 400)

    def test_expired_token_is_refused(self):
        state = self.begin()
        self.assertEqual(self.finish(token(state, iat=int(time.time()) - 600)).status_code, 400)

    def test_non_superuser_is_refused(self):
        state = self.begin()
        self.assertEqual(self.finish(token(state, superuser=False)).status_code, 403)

    def test_local_account_with_password_is_not_taken_over(self):
        User.objects.create_user("manage.william", password=secrets.token_urlsafe(16))
        r = self.finish(token(self.begin()))
        self.assertEqual(r.status_code, 403)
        u = User.objects.get(username="manage.william")
        self.assertFalse(u.is_staff or u.is_superuser)

    def test_next_must_stay_inside_admin(self):
        for bad in ("https://evil.example/", "//evil.example/admin/", "/p/x/"):
            state = self.begin(nxt=bad)
            r = self.finish(token(state))
            self.assertEqual(r["Location"], "/admin/", bad)
            self.client.logout()
        state = self.begin(nxt="/admin/audits/lead/")
        self.assertEqual(self.finish(token(state))["Location"], "/admin/audits/lead/")

    def test_start_is_get_only(self):
        self.assertEqual(self.client.post("/sso/manage/").status_code, 405)

    def test_verify_token_unit(self):
        tok = token("d" * 43, iat=1000)
        self.assertEqual(manage_sso.verify_token(tok, SECRET, AUD, now=1050)["sub"], "william")
        for bad in ("", "v1.a", "v2.x.y", tok + "x"):
            with self.assertRaises(ValueError):
                manage_sso.verify_token(bad, SECRET, AUD, now=1050)
