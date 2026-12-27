# LeadScout

A website audit engine that finds businesses whose sites are costing them
customers, scores how good a lead each one is, and drafts the first message.

Built to run standalone now and be consumed by JamiiTek's dashboard later over
the API. Nothing in here requires a paid service.

---

## The core idea

The version of this in every "AI agency" carousel builds a full website mockup
for every lead before anyone has replied. At a realistic cold-outreach close
rate you'd be building 200 mockups to land one job.

This flips the order:

```
      THEIR VERSION                        THIS VERSION
      ─────────────                        ────────────
  find → audit → REBUILD → contact     find → audit → contact → REBUILD
         ↑                                                       ↑
   expensive, for everyone                     expensive, only for repliers
```

Everything before a reply must be near-free. Everything after a reply can cost
real time, because someone is actually paying attention.

---

## System flow

```
┌─────────────────────────────────────────────────────────────────────┐
│  INTAKE                                                             │
│                                                                     │
│  A. Owner scans themselves     B. You import a list                 │
│     public page on jamiitek       CSV from Google Maps,             │
│     they type their own URL       directories, done by hand         │
│              │                              │                       │
│              └──────────────┬───────────────┘                       │
└─────────────────────────────┼───────────────────────────────────────┘
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  ENGINE  (audits/engine/)                                           │
│                                                                     │
│  fetcher.py     normalise URL → SSRF guard → fetch HTML → SSL check │
│       ▼                                              free, ~1s      │
│  heuristics.py  ~30 checks across design/mobile/speed/seo/trust     │
│       ▼                                              free, ~200ms   │
│  scorer.py      findings → 5 bucket scores → overall → opportunity  │
│       ▼                                              free, instant  │
│  ─────────────────── QUICK depth stops here ──────────────────────  │
│       ▼                                                             │
│  ai_notes.py    Groq rewrites findings into owner-facing language   │
│       ▼                                              free tier, ~2s │
│  ─────────────────── STANDARD depth stops here ───────────────────  │
│       ▼                                                             │
│  pagespeed.py   Google PSI real Lighthouse metrics                  │
│  ai_notes.py    business classification + outreach draft            │
│                                                      free, ~45s     │
│  ─────────────────── DEEP depth ──────────────────────────────────  │
└─────────────────────────────┼───────────────────────────────────────┘
                              ▼
┌─────────────────────────────────────────────────────────────────────┐
│  STORAGE (audits/models.py)                                         │
│  Lead ──< Audit                                                     │
│    └──< Contact ──< Outreach                                        │
└─────────────────────────────┼───────────────────────────────────────┘
                              ▼
┌──────────────────────────┬──────────────────────────────────────────┐
│  PUBLIC OUTPUT           │  INTERNAL OUTPUT                         │
│  score + issues + summary│  opportunity score, outreach draft,       │
│  → the owner sees this   │  contacts → /api/leads/ → JamiiTek        │
│                          │     dashboard consumes this later        │
└──────────────────────────┴──────────────────────────────────────────┘
```

### Two scores, and why they're separate

| | Who sees it | What it means |
|---|---|---|
| **Overall score** | The business owner | How bad the site is, 0–100 |
| **Opportunity** | Only you | How good a lead this is, 0–100 |

They are not the same. A parked holding page scores terribly and is a useless
lead — nobody's there. A site scoring 96 is a great site and a dead lead.
`opportunity` is multiplicative: brokenness × aliveness, so a healthy site can
never rank as a lead no matter how active the business is.

### Why the AI doesn't do the scoring

The heuristics score. The LLM only rewrites and drafts. This means:

- Scoring is deterministic — same site, same score, every time
- You can audit 500 sites for zero tokens
- The model cannot hallucinate a problem, because it only ever sees findings
  the code already proved from the HTML
- If Groq is down, the scanner still works — it falls back to templates

---

## What it costs to run

| Component | Service | Cost |
|---|---|---|
| Web app | Render free tier | $0 |
| Database | Supabase free tier | $0 |
| Heuristic scoring | your own code | $0 |
| AI summaries | Groq free tier | $0 |
| Lighthouse metrics | PageSpeed Insights API | $0 |
| Lead discovery | manual CSV, not Places API | $0 |

Google Places API is deliberately not used. It bills per request and you don't
need 10,000 leads — you need 50 good ones to find out whether this works.
Collect them by hand first.

---

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # DATABASE_URL can stay empty → uses SQLite
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Public scanner: `http://localhost:8000/`
Dashboard (works from day one): `http://localhost:8000/admin/`

### Try it

```bash
# offline sanity check of the scoring, no network needed
python tests_engine.py

# one real site
python manage.py audit_url jamiitek.com

# full pass with PageSpeed + AI outreach draft, saved as a Lead
python manage.py audit_url someclient.co.tz --depth deep --save

# a whole list
python manage.py batch_audit --file leads.csv --depth quick --delay 2
python manage.py batch_audit --hot --depth deep --limit 10
```

`leads.csv` needs a header row; only `website` is required:

```csv
website,business_name,city,industry
example.co.tz,Example Hardware,Dar es Salaam,retail
```

---

## API contract for the JamiiTek dashboard

Auth is DRF token. Create one in the admin under Tokens, then:

```
Authorization: Token <your-token>
```

| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/api/scan/` | Public. `{"url": "..."}` → score. No auth. |
| `GET` | `/api/leads/` | Lead list. Filters: `status`, `city`, `industry`, `min_opportunity`, `q` |
| `GET` | `/api/leads/{id}/` | One lead with contacts and latest audit |
| `POST` | `/api/leads/{id}/rescan/` | Re-run. Body: `{"depth": "deep"}` |
| `GET` | `/api/leads/stats/` | Dashboard summary tiles |
| `GET` | `/api/audits/` | Audit history |
| `GET/POST` | `/api/contacts/` | Owner contact records |
| `GET/POST` | `/api/outreach/` | Message log |
| `POST` | `/api/outreach/{id}/mark_sent/` | Marks sent, advances lead status |

So the JamiiTek dashboard is a read-mostly client:

```python
# in your jamiitek project
resp = requests.get(
    f"{LEADSCOUT_URL}/api/leads/?min_opportunity=70",
    headers={"Authorization": f"Token {LEADSCOUT_TOKEN}"},
    timeout=10,
)
```

Set `CORS_ALLOWED_ORIGINS=https://jamiitek.com` so only your dashboard can call
it from a browser. Never `*` — the internal API exposes outreach drafts.

---

## Deploying to Render

Build command:

```
pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate
```

Start command:

```
gunicorn config.wsgi:application
```

Environment variables: everything in `.env.example`. `DATABASE_URL` comes from
Supabase → Connect → Session pooler. Render can't reach Supabase's direct
`db.<ref>.supabase.co` host (IPv6 only), so the user is `postgres.<ref>` and the
host is `aws-…pooler.supabase.com`.

**Row level security.** Supabase serves every table in `public` through its Data
API with a key that is meant to be public. After every `migrate`, LeadScout
enables row level security (with no policies) on each table it owns, so that
API sees nothing while Django, which connects as the table owner, works as
before. The build log shows `Enabled row level security on N table(s).` the
first time. Tests: `python manage.py test audits` (set `DATABASE_URL` to a
PostgreSQL database to run the PostgreSQL ones).

**Don't run `batch_audit` on Render.** Free-tier instances have tight memory and
a request timeout. Crawling runs on your own machine; Render only serves the
public scanner and the API.

---

## Build order

The order matters more than the code. Each step should earn its keep before you
start the next.

1. **Calibrate the scoring.** Nothing else matters until this passes. The
   scoring has to agree with your own judgement before a client ever sees a
   number. Full loop, no hand-collecting:

   ```bash
   # harvest candidate sites from any directory or listing page
   python manage.py discover --url https://a-directory.co.tz/category/hardware \
       --exclude jamiitek.com --city "Dar es Salaam" --out candidates.csv

   # score them all
   python manage.py batch_audit --file candidates.csv --delay 2

   # anything scoring badly becomes the target list automatically
   python manage.py build_calibration --max-score 50 \
       --built jamiitek.com,mayila-herbal.co.tz,mmexy.com,rodepoultry.co.tz,pendoessence.co.tz

   # now check the two groups actually separate
   python manage.py calibrate --config calibration.json --save-csv report.csv
   ```

   `build_calibration` refuses to put your own sites in the target list, which
   is the mistake that makes a calibration run meaningless.

   You need **clean separation**: your worst site must outscore the best target.
   The report also names which checks do the separating, and which fire on
   everything — the latter are noise costing score without discriminating, so
   lower their penalties in `heuristics.py` and run it again.

2. **Public scanner on jamiitek.com** — done. This is the piece that can make
   money before the rest exists. Every scan is a business owner who has just
   been shown, by a neutral-looking tool, that their site has problems. Point
   the WhatsApp number in `scan.html` at your real number.

3. **Email capture** — done. The scores are free; the written explanation is
   gated behind an email address. A captured email becomes a `Contact` with
   `confidence=CONFIRMED`, because an owner who typed their own address after
   being shown a problem is the warmest lead the system can produce — far
   better than anything crawled.

   Two details that matter: giving an email does **not** consume a second
   rate-limit slot (charging twice would block the exact conversion the page
   exists for), and there's a hidden honeypot field that bots fill and humans
   never see.

4. **Before/after hero** — done. One rebuilt fold, published at `/p/<slug>/`.

   ```bash
   python manage.py make_preview --url someclient.co.tz
   python manage.py make_preview --hot --limit 5
   ```

   The "after" is built from *their own* assets — their name, photo, phone,
   service headings — because a generic template with a name pasted in reads as
   spam, while their own photo in a modern layout reads as real work. Palette is
   picked by detected industry, so a plumber and a dental clinic don't get the
   same colours.

   The "before" thumbnail uses WordPress's free mshots service, which means no
   Playwright and no memory-hungry browser on the server.

   This is the only step that costs an LLM call per lead, so it is never run in
   bulk. Build previews after a reply, or on a handful of hot leads you picked
   deliberately. `Preview.view_count` tracks opens — a preview opened three
   times is a conversation waiting to happen.

5. **Contact finding** — semi-manual. The site's own footer, Instagram bio and
   Maps listing beat any paid enrichment API for small local businesses.
   `Contact.confidence` exists so you never treat a guessed email like a found
   one.

6. **Outreach** — WhatsApp, not email. Local SMEs live there. Keep volume low
   and personalisation high; bulk unsolicited messaging gets numbers banned.

7. **JamiiTek dashboard** — last. The admin is a working dashboard until then.

---

## Things that will bite you

- **The scanner is a public URL fetcher.** `fetcher.py` blocks private IP ranges
  for a reason. Don't remove that guard.
- **PageSpeed is slow.** 20–40s per call. It never runs in a web request.
  The public scan's phone photo (`engine/evidence.py`, `evidence_jobs.py`)
  calls it from a background thread after the score is shown, at most 2 at a
  time, and the page polls `/scan/evidence/<id>/`. Turn it off with
  `SCAN_EVIDENCE_ENABLED=False` in settings. Without `PAGESPEED_API_KEY` the
  shared free quota runs out fast and the photo simply doesn't appear.
- **Rate limiting is in-memory.** Fine on one instance. If you ever scale to two
  workers, move it to Redis or the database.
- **Cold email abroad has legal rules.** GDPR in the EU, CAN-SPAM in the US.
  WhatsApp to local businesses is a different and simpler situation.
- **Don't insult the site in outreach.** Somebody built it, sometimes the owner's
  nephew. The `OUTREACH_SYSTEM` prompt forbids it — keep it that way.

---

## The public site (scan.jamiitek.co.tz)

Visitors never need an account; login is for the admin only.

| | What the visitor sees |
|---|---|
| **Free** | overall score, the five sub-scores, and the titles of the top 3 issues |
| **After leaving a name + WhatsApp or email** | every issue with its evidence and fix, and the written summary |

The details they leave are saved as a confirmed `Contact` on the lead.
Change the free slice with `SCAN_FREE_ISSUES` (default 3).

- `GET /` — the page. No database, session or CSRF token, gzip, `Cache-Control: public, max-age=300`.
- `POST /scan/run/` — `{url}` → free part of the report.
- `POST /scan/unlock/` — `{id, name, whatsapp?, email?}` → full report.
- `/api/scan/` is unchanged, because JamiiTek's server calls it.

Every response carries `Server-Timing: app;dur=<ms>`, so the server's own time
shows in the browser's DevTools.

---

## Background lead pipeline (Dec 2026)

LeadScout now finds leads on its own and keeps them moving, with no paid
worker or cron. Code: `audits/lead_pipeline.py`.

1. **Find** - one small OpenStreetMap search per step (one kind of business,
   one part of one city), up to `discover_per_day`. Only named, contactable
   local businesses; chains, banks, telecoms and government are skipped.
   Businesses with no website at all go straight to "report ready".
2. **Check** - a few sites per step, at standard depth. Healthy sites are set
   aside; sites that don't open are treated as hot leads.
3. **Draft** - Kiswahili WhatsApp and email drafts for the best leads with a
   mobile number or email. Every draft ends with an opt-out line ("jibu ACHA").
4. **Poster** - one sample poster per step from JamiiTek Studio for hot leads.

**Nothing is ever sent automatically.** Each draft is a button that opens
WhatsApp (wa.me) or the mail app with the text filled in; a person reads it,
sends it, and presses "Nimetuma".

How it runs: any request starts a step in a background thread at most once a
minute, and a database lock lets only one step run every
`step_every_minutes`. An uptime monitor pinging the site every 5 minutes keeps
the free Render service awake and the pipeline moving.

Where to see it:
- Admin: `/admin/audits/lead/board/` (the "Ubao wa wateja" button on Leads)
- Settings and on/off switch: `/admin/audits/pipelinestate/`
- JamiiTek Manage, through `/api/admin/pipeline/`, `/api/admin/leads/<id>/`,
  `/api/admin/leads/<id>/action/` and `/api/admin/pipeline/run/`
  (header `X-Admin-Key`)

Environment:

| Variable | Default | Meaning |
|---|---|---|
| `PIPELINE_AUTORUN` | `true` | `false` stops requests from starting steps |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | retired models fall back to this |
| `OUTREACH_SENDER_NAME` | `JamiiTek` | name signed under drafts |
| `STUDIO_PITCH_URL` | empty | e.g. `https://studio.jamiitek.co.tz` |
| `STUDIO_PITCH_KEY` | empty | same value as `PITCH_API_KEY` on Studio |
| `PUBLIC_BASE_URL` | `https://scan.jamiitek.co.tz` | used in poster links |

Business listings (c) OpenStreetMap contributors, ODbL.

## Sample websites for leads (`/mfano/<id>/`)

Before a lead's message is drafted, the pipeline gives it a sample website and
the message links to it (its WhatsApp preview shows the studio poster). How the
site is made is set in the admin under *Pipeline settings → site source*:

- **template**: upload a zip (index.html plus its css/js/images) in the admin
  under *Website templates*, and say which business groups it suits. Put
  placeholders where the business's details go: `{{jina}}`, `{{aina}}`,
  `{{mji}}`, `{{simu}}`, `{{simu_link}}`, `{{whatsapp_link}}`, `{{barua_pepe}}`,
  `{{ramani_link}}`, `{{ramani_embed}}`, `{{rangi}}`, `{{herufi}}`, `{{kitufe}}`,
  `{{mwaka}}` (English aliases work too, see `audits/sites.py`). Wrap optional
  parts in `<!--kama:barua_pepe-->...<!--/kama-->`. *Hakiki* opens the template
  filled with a made-up business.
- **builtin**: `audits/site_templates/msingi.html`, the default when no
  template suits (it matches the studio poster).
- **ai**: only when someone presses "Tovuti ya mfano: AI" (or the setting is
  `ai`). Groq writes one full page from the business's name, kind, city and
  contacts only; scripts, iframes and forms are stripped.

Remaking a site (admin action, or the Manage buttons) keeps the same link.
Pages are served with a sandbox CSP and `noindex`.

## How many leads

Since Dec 26 the finder walks 25 cities (big ones cut into finer tiles), asks
OpenStreetMap only for places with a phone, WhatsApp, email or website, and
takes up to 300 new leads a day with one search every 5 minutes (backing off
30 minutes when refused). One full round is about 2,000 searches, roughly a
week. `/api/admin/pipeline/` reports `search_done`/`search_total` and
`osm_leads`, which Manage shows.

## Overture Maps (second source)

About once a month the pipeline copies Tanzanian businesses from the newest
Overture Maps Places release (`audits/engine/overture.py`): it reads only the
row groups inside Tanzania's box with HTTP range requests (a few MB of the
12 GB release), keeps places whose address says TZ, drops chains, closed
places and non-businesses, and stores them as `OvertureCandidate`. Each step
then moves up to `overture_per_step` (default 20) onto the board, inside the
same daily limit, mobile numbers without a website first. Measured on release
2026-12-16.0: 18,647 usable places, 9,537 with a mobile number and no website,
8,337 with a website. Licence CDLA Permissive 2.0, attribution "Overture Maps
Foundation". Set `OVERTURE_AUTOIMPORT=false` to stop the monthly copy.
