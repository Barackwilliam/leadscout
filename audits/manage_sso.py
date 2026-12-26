"""Ingia admin kwa akaunti ya JamiiTek Manage (single sign-on).

Mtiririko:
1. Ukurasa wa kuingia wa admin una kitufe "Ingia kwa akaunti ya Manage" ->
   ``/sso/manage/`` hapa. Tunatengeneza ``state`` ya bahati nasibu, tunaiweka
   kwenye session, kisha tunampeleka mtu Manage (``MANAGE_SSO_URL``).
2. Manage inamtaka aingie (username + password + 2FA zake za kawaida), inahakiki
   kuwa ni superuser, kisha inarudisha hapa ``/sso/manage/callback/?token=...``.
3. Token ina sahihi ya HMAC-SHA256 kwa ``MANAGE_SSO_SECRET`` (siri ya Render tu,
   thamani ile ile iko Manage). Tunakagua sahihi, ``aud``, muda (dakika 2) na
   ``state`` ya session hii, kisha tunamwingiza kama admin.

``/admin/login/`` inampeleka mtu moja kwa moja kwenye fomu ya Manage (mmiliki, Des 26
2026: "Ndiyo, ruka ukurasa"). Fomu ya password ya hapa (akiba, Manage ikiwa haipatikani)
iko kwenye ``/admin/login/?akiba=1``.

Password za Manage hazifiki hapa kamwe. ``MANAGE_SSO_SECRET`` ikiwa tupu, kitufe
hakionekani na njia zote mbili zinajibu 404.

Akaunti ya admin hapa inaitwa ``manage.<username>`` na haina password yake: inaweza
kuingia tu kupitia Manage.
"""
import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth import get_user_model, login
from django.http import Http404, HttpResponse
from django.shortcuts import redirect
from django.utils.html import escape
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

VERSION = "v1"
ISSUER = "jamiitek-manage"
SESSION_KEY = "manage_sso"
FLOW_MAX_AGE = 10 * 60      # sekunde: muda wa kuingia Manage na kurudi
LEEWAY = 30                 # sekunde: tofauti ndogo ya saa kati ya seva
USERNAME_PREFIX = "manage."
_STATE_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")


def _secret() -> str:
    return getattr(settings, "MANAGE_SSO_SECRET", "") or ""


def enabled() -> bool:
    return bool(_secret() and getattr(settings, "MANAGE_SSO_URL", ""))


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def verify_token(token: str, secret: str, audience: str, now: float | None = None) -> dict:
    """Payload ya token iliyo halali, au ValueError."""
    now = time.time() if now is None else now
    parts = (token or "").split(".")
    if len(parts) != 3 or parts[0] != VERSION:
        raise ValueError("format")
    signed = f"{parts[0]}.{parts[1]}".encode()
    expected = hmac.new(secret.encode(), signed, hashlib.sha256).digest()
    try:
        given = _b64d(parts[2])
        payload = json.loads(_b64d(parts[1]))
    except (ValueError, TypeError):
        raise ValueError("format")
    if not hmac.compare_digest(expected, given):
        raise ValueError("signature")
    if not isinstance(payload, dict):
        raise ValueError("format")
    if payload.get("iss") != ISSUER or payload.get("aud") != audience:
        raise ValueError("audience")
    exp, iat = payload.get("exp"), payload.get("iat")
    if not isinstance(exp, (int, float)) or not isinstance(iat, (int, float)):
        raise ValueError("format")
    if now > exp + LEEWAY or iat > now + LEEWAY:
        raise ValueError("expired")
    if not payload.get("superuser"):
        raise ValueError("not_superuser")
    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub or len(sub) > 140:
        raise ValueError("format")
    return payload


def _safe_next(request, value: str) -> str:
    if (value and value.startswith("/admin/")
            and url_has_allowed_host_and_scheme(value, allowed_hosts={request.get_host()},
                                                require_https=request.is_secure())):
        return value
    return "/admin/"


def login_link(request) -> str:
    """Anwani ya kitufe kwenye ukurasa wa kuingia ('' ikiwa SSO imezimwa)."""
    if not enabled():
        return ""
    nxt = _safe_next(request, request.GET.get("next", ""))
    return "/sso/manage/?" + urlencode({"next": nxt})


def context(request):
    """Context processor: ``manage_sso_link`` kwa template ya login ya admin."""
    if not request.path.startswith("/admin/"):
        return {}
    return {"manage_sso_link": login_link(request)}


MESSAGES = {
    "expired": "Muda wa kuingia umepita. Jaribu tena.",
    "state": "Ombi hili halikuanzia kwenye kivinjari hiki. Jaribu tena kutoka ukurasa wa kuingia.",
    "not_superuser": "Akaunti yako ya Manage si superuser, kwa hiyo haiwezi kuingia admin hii.",
    "local_account": "Kuna akaunti ya kawaida yenye jina hili hapa. Mwambie msimamizi aiondoe kwanza.",
}


def _fail(reason: str, status: int = 400) -> HttpResponse:
    text = MESSAGES.get(reason, "Imeshindikana kuthibitisha kuingia kutoka Manage. Jaribu tena.")
    html = (
        '<!DOCTYPE html><html lang="sw"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="robots" content="noindex, nofollow"><title>Kuingia kumeshindikana</title></head>'
        f'<body><main><h1>Kuingia kumeshindikana</h1><p>{escape(text)}</p>'
        '<p><a href="/admin/login/">Rudi kwenye ukurasa wa kuingia</a></p></main></body></html>'
    )
    return HttpResponse(html, status=status)


@never_cache
@require_GET
def start(request):
    if not enabled():
        raise Http404
    state = secrets.token_urlsafe(32)
    request.session[SESSION_KEY] = {
        "state": state,
        "next": _safe_next(request, request.GET.get("next", "")),
        "at": int(time.time()),
    }
    sep = "&" if "?" in settings.MANAGE_SSO_URL else "?"
    return redirect(settings.MANAGE_SSO_URL + sep + urlencode({"state": state}))


def _user_for(payload: dict):
    User = get_user_model()
    username = (USERNAME_PREFIX + payload["sub"])[:150]
    user = User.objects.filter(username=username).first()
    if user is None:
        user = User(username=username)
        user.set_unusable_password()
    elif user.has_usable_password():
        # Mtu alijisajili kwa jina hili. Hatumpi mamlaka ya admin.
        return None
    user.is_active = True
    user.is_staff = True
    user.is_superuser = True
    name = str(payload.get("name") or "")[:150]
    if name:
        user.first_name = name
    user.save()
    return user


@never_cache
@require_GET
def callback(request):
    if not enabled():
        raise Http404
    flow = request.session.pop(SESSION_KEY, None)
    if not isinstance(flow, dict) or not flow.get("state"):
        return _fail("state")
    if time.time() - int(flow.get("at") or 0) > FLOW_MAX_AGE:
        return _fail("expired")
    audience = getattr(settings, "MANAGE_SSO_AUDIENCE", "")
    try:
        payload = verify_token(request.GET.get("token", ""), _secret(), audience)
    except ValueError as err:
        return _fail(str(err), status=403 if str(err) == "not_superuser" else 400)
    state = payload.get("state")
    if not isinstance(state, str) or not _STATE_RE.match(state) \
            or not hmac.compare_digest(state.encode(), str(flow["state"]).encode()):
        return _fail("state")
    user = _user_for(payload)
    if user is None:
        return _fail("local_account", status=403)
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return redirect(_safe_next(request, flow.get("next") or ""))


def admin_login(request):
    """``/admin/login/``: moja kwa moja kwenye fomu ya Manage; ``?akiba=1`` = fomu ya hapa."""
    from django.contrib import admin

    if (request.method == "GET" and enabled() and "akiba" not in request.GET
            and not (request.user.is_authenticated and request.user.is_staff)):
        return redirect(login_link(request))
    return admin.site.login(request)
