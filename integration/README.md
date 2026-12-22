# Dropping LeadScout into JamiiTek

Public scanner on `jamiitek.com/tools/scan/`, staff lead dashboard on
`jamiitek.com/tools/leads/`. All traffic goes through your own server — the
browser never talks to LeadScout directly.

```
visitor ──▶ jamiitek.com/tools/scan/run/ ──▶ leadscout.onrender.com/api/scan/
                    (your server)                    (private)
```

Why proxy instead of calling LeadScout from JavaScript:

- the API token never reaches the browser
- no CORS setup at all
- the LeadScout URL stays private, so nobody hammers it directly
- you can rate limit and cache on the JamiiTek side too
- if LeadScout is down, you control the error message a visitor sees

## Install

1. Make a `tools` app inside jamiitek (or reuse an existing one) and copy in:

   ```
   tools/leadscout_client.py
   tools/views.py
   tools/urls.py
   tools/templates/tools/scan.html
   tools/templates/tools/leadscout_dashboard.html
   ```

2. Root `urls.py`:

   ```python
   path("tools/", include("tools.urls")),
   ```

3. jamiitek `settings.py`:

   ```python
   LEADSCOUT_URL = os.environ.get("LEADSCOUT_URL", "https://leadscout.onrender.com")
   LEADSCOUT_TOKEN = os.environ.get("LEADSCOUT_TOKEN", "")
   ```

4. Get the token: on LeadScout, `/admin/` → Tokens → Add → pick your user.
   Put it in jamiitek's env as `LEADSCOUT_TOKEN`. Never commit it.

5. Contact details come from settings, not the template. Add to jamiitek
   `settings.py` if you want to override the defaults:

   ```python
   CONTACT_WHATSAPP = os.environ.get("CONTACT_WHATSAPP", "255750910158")
   CONTACT_EMAIL = os.environ.get("CONTACT_EMAIL", "info@jamiitek.com")
   CONTACT_NAME = os.environ.get("CONTACT_NAME", "JamiiTek")
   ```

## Keep Render awake

Free-tier Render sleeps after 15 minutes idle, and a cold start takes nearly a
minute. The first visitor after a quiet period will assume the tool is broken.

Set up a free cron at cron-job.org hitting `https://leadscout.onrender.com/`
every 10 minutes. Nothing to install.

## What each side owns

| | LeadScout | JamiiTek |
|---|---|---|
| Scoring engine | yes | no |
| Database of leads | yes | no |
| Public scan page | yes (bare) | yes (branded, this one) |
| Lead dashboard | Django admin | this dashboard |
| API token | issues it | holds it, server-side only |

## Security notes

- `scan_run` strips `opportunity`, `opportunity_label` and `outreach_draft`
  before returning anything to a browser. LeadScout's public serializer already
  excludes them; this is the second gate. Don't remove it.
- `dashboard` and `lead_detail` are `@staff_member_required`. They expose
  opportunity scores and outreach drafts — never make them public.
- `scan_run` is `csrf_exempt` because it's a public endpoint with no session.
  That's fine here; it would not be fine on anything that changes your data.
