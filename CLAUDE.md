# CLAUDE.md — LeadScout (scan.jamiitek.co.tz)

Faili hili ni "kumbukumbu" ya project. Linasomwa kiotomatiki mwanzoni mwa kila session. Ni chanzo kikuu cha ukweli kuhusu project hii: lisome kwanza, liamini, na liweke likiwa sahihi.

## 🔒 SHERIA ZA KUDUMU (Claude: soma na fuata hizi kila session)

**A. Mwanzo wa session**
1. Soma faili hili lote kabla ya kufanya kitu chochote.
2. Kama sehemu zilizo chini bado zina `[placeholders]`: project hii haijaandikiwa bado. Chunguza code (folders, package.json/requirements, config files), jaza kila sehemu, commit na push, kisha nieleze kwa ufupi ulichojaza.
3. Kama faili tayari limejazwa: nieleze kwa mistari 3-5 hali ilivyo sasa na hatua inayofuata, kisha niulize tuanze na nini. Usianze kazi kabla sijajibu.
4. Usisome files nyingi bila sababu. Soma tu zinazohitajika kwa kazi iliyopo, ili kuokoa token.

**B. Wakati wa kazi**
1. Fuata Maamuzi muhimu na Conventions zilizo hapa chini. Usizijadili upya bila sababu.
2. Ukitaka kufanya kitu kinachopingana na faili hili, niulize kwanza.
3. Kabla ya mabadiliko makubwa (kufuta files, kubadilisha database schema, kubadilisha stack, ku-install dependencies mpya), nieleze mpango kwa ufupi na usubiri nikubali.
4. Kazi ikiwa na hatua nyingi, fanya hatua moja baada ya nyingine na uthibitishe kila moja inafanya kazi.
5. Majibu yawe mafupi na ya moja kwa moja. Usirudie code nzima kama umebadilisha mistari michache tu.

**C. Ku-update faili hili (kiotomatiki)**
1. Kila unapokamilisha kazi kamili (feature, bug fix, refactor, au badiliko la muundo), update faili hili KABLA ya ku-commit, na mabadiliko yake yaingie kwenye commit ile ile.
2. Sehemu za ku-update: Hali ilivyo sasa; Hatua zinazofuata; Maamuzi muhimu (uamuzi + sababu, mstari mmoja); Bugs zinazojulikana; Stack / Muundo / Commands / Env vars ikiwa zimebadilika.
3. Usi-update kwa kila badiliko dogo (typo, mstari mmoja). Ni kwa kila kazi iliyokamilika tu.
4. Nikisema "tumemaliza", fanya update ya mwisho, commit, push, kisha nionyeshe kwa ufupi ulichobadilisha.

**D. Ubora wa faili hili**
- Andika hali ya sasa tu, sio historia ("leo tulifanya…" hapana).
- Lisizidi mistari ~200. Likikaribia, fupisha na ondoa maelezo yaliyopitwa na wakati.
- Usiguse sehemu ambazo hazijabadilika.
- KAMWE usiweke password, API keys, tokens, au data binafsi humu.

**E. Git**
- Commit messages ziwe wazi, kwa mfano: `feat: ongeza login ya Google`, `fix: rekebisha hesabu ya bei`.
- Usi-push kwenye `main` moja kwa moja kama project inatumia branches. Angalia sehemu ya Conventions.
- Usi-commit `.env` au files zenye siri.

## 📌 Project ni nini
LeadScout ni injini ya ukaguzi wa tovuti na kutafuta wateja (leads) wa JamiiTek, hewani kama scan.jamiitek.co.tz. Mmiliki wa biashara anakagua tovuti yake bure (alama 0-100 + matatizo), na nyuma ya pazia mfumo unatafuta biashara za Tanzania, unazikagua, unapima "opportunity" na kuandaa rasimu za ujumbe kwa staff. Ni bidhaa tofauti (repo, Render na database zake) iliyounganishwa na JamiiTek Manage kwa API + SSO. Lengo: wateja wapya wa website kwa gharama ya sifuri.

## 🛠️ Tech stack
- Lugha: Python 3.12.4
- Frontend: Django templates (`templates/audits/scan.html`, `templates/web/`), CSS/JS za kawaida
- Backend: Django 5.0, Django REST Framework (token auth), gunicorn, WhiteNoise, BeautifulSoup + lxml, pyarrow (Overture)
- Database: PostgreSQL kwenye Supabase (session pooler, `DATABASE_URL`); SQLite ikiwa `DATABASE_URL` tupu. RLS inawashwa kwa kila jedwali baada ya `migrate` (`audits/db_security.py`)
- Auth: Django admin; staff wanaingia kwa akaunti ya Manage kupitia SSO (`audits/manage_sso.py`)
- Hosting / Deploy: Render free (`render.yaml`, service `leadscout`); Render account yake, tofauti na JamiiTek (sheria ya mmiliki; account yenyewe haijathibitishwa hapa)
- Huduma za nje: Groq (AI, bure), Google PageSpeed Insights, OpenStreetMap (kutafuta biashara), Overture Maps (chanzo cha pili, kila mwezi), mshots ya WordPress (picha ya "before"), JamiiTek Studio (posta za mfano)

## 📁 Muundo wa project
```
config/                 # settings, urls, middleware, wsgi
audits/engine/          # injini: fetcher (SSRF guard) → heuristics (~30 checks) → scorer → ai_notes → pagespeed; discovery, overture, evidence (picha ya simu), photos, readability, preview
audits/models.py        # Lead ──< Audit, Contact ──< Outreach, Preview, PipelineState, OvertureCandidate, templates za tovuti
audits/web_views.py     # ukurasa wa umma: /, /scan/run/, /scan/unlock/, /scan/evidence/
audits/lead_pipeline.py # pipeline ya nyuma: Tafuta → Kagua → Rasimu → Posta
audits/outreach.py      # rasimu za WhatsApp / email / SMS / simu
audits/sites.py, site_views.py, templates_api.py, site_templates/  # tovuti za mfano /mfano/<id>/, templates (zip) na placeholders {{jina}} n.k.
audits/email_site.py    # email ya domain ya biashara = huenda ina tovuti
audits/admin_api.py, pipeline_api.py  # API za Manage (header X-Admin-Key)
audits/manage_sso.py    # kuingia admin kwa akaunti ya JamiiTek Manage
audits/management/commands/  # audit_url, batch_audit, discover, calibrate, build_calibration, make_preview
integration/            # code ya zamani ya kuweka scan ndani ya jamiitek (/tools/), sasa Manage inatumia API
tests_engine.py         # jaribio la scoring bila mtandao
```

## ▶️ Jinsi ya ku-run
```
pip install -r requirements.txt && cp .env.example .env   # DATABASE_URL tupu = SQLite
```
```
python manage.py migrate && python manage.py runserver
```
```
# Render: pip install -r requirements.txt && collectstatic --noinput && migrate ; start: gunicorn config.wsgi:application
```
```
python tests_engine.py && python manage.py test audits   # weka DATABASE_URL ya Postgres kwa tests za Postgres
```
- Ukaguzi wa tovuti moja: `python manage.py audit_url <domain> [--depth quick|standard|deep] [--save]`
- `batch_audit` USIENDESHE kwenye Render (RAM ndogo); endesha kwenye mashine yako.

## 🔑 Environment variables
Majina tu, bila values. Values zinakaa kwenye `.env` / Render → Environment (`.env.example`).
- `SECRET_KEY DEBUG ALLOWED_HOSTS RENDER_EXTERNAL_HOSTNAME`: msingi wa Django
- `DATABASE_URL`: Supabase (session pooler, user `postgres.<ref>`)
- `CORS_ALLOWED_ORIGINS`: dashibodi tu, KAMWE `*`
- `GROQ_API_KEY GROQ_MODEL`: AI (bila key, maandishi ya template)
- `PAGESPEED_API_KEY`: quota ya PageSpeed
- `CONTACT_WHATSAPP CONTACT_EMAIL CONTACT_NAME OUTREACH_SENDER_NAME`: mawasiliano kwenye ukurasa na rasimu
- `SCAN_RATE_LIMIT_PER_HOUR SCAN_UNLOCK_LIMIT_PER_HOUR SCAN_FREE_ISSUES`: kikomo na sehemu ya bure ya ripoti
- `JAMIITEK_ADMIN_KEY`: API ya Manage; = `LEADSCOUT_ADMIN_KEY` kwenye JamiiTek
- `MANAGE_SSO_SECRET MANAGE_SSO_URL`: SSO; = `LEADSCOUT_SSO_SECRET` kwenye JamiiTek
- `PIPELINE_AUTORUN PUBLIC_BASE_URL OVERTURE_AUTOIMPORT`: pipeline ya nyuma
- `STUDIO_PITCH_URL STUDIO_PITCH_KEY`: posta za mfano kutoka Studio; key = `PITCH_API_KEY` ya Studio

## 🧭 Maamuzi muhimu
- Kagua → wasiliana → jenga upya (si kujenga mockup kwa kila lead), kwa sababu kazi ghali ifanywe kwa waliojibu tu.
- Heuristics ndizo zinatoa alama, AI inaandika upya na kuandaa rasimu tu, kwa sababu alama ziwe sawa kila mara na AI isibuni tatizo.
- Alama mbili tofauti: Overall (mmiliki anaiona) na Opportunity (ndani tu, brokenness × aliveness), kwa sababu tovuti nzuri si lead na ukurasa uliokufa si mteja.
- Huduma za bure tu (Render free, Supabase free, Groq, PSI, OSM); Google Places API haitumiki kwa sababu inalipisha kwa ombi.
- `fetcher.py` inazuia IP za ndani (SSRF): usiiondoe, kwa sababu scanner ni URL fetcher ya umma.
- PageSpeed haiendeshwi ndani ya ombi la web (20-40s): thread ya nyuma, max 2, ukurasa unauliza `/scan/evidence/<id>/`.
- Rate limit iko RAM (instance moja); ukiongeza workers, ihamie Redis/DB.
- HAKUNA ujumbe unaotumwa kiotomatiki: rasimu ni kitufe cha wa.me/mailto, staff anatuma na kubonyeza "Nimetuma"; kila rasimu ina mstari wa kujiondoa.
- Rasimu za ujumbe ziko kwa Kiingereza kwa mpangilio wa mmiliki (Des 31 2026: "weka tu ujumbe uwe kingereza na uwe wa namna hii"; migration 0015).
- Namba isiyo kwenye WhatsApp: rasimu ya SMS, maandishi ya simu, au email kwanza (#27, migration 0013).
- Email ya domain ya biashara (si gmail n.k.) inakaguliwa kwanza kama tovuti kabla ya kusema "haina tovuti" (Des 27, mmiliki: "Rekebisha").
- Tovuti za JavaScript na cookie walls hazipewi matatizo ya kubuni (#25).
- Tovuti ya mfano kwa kila lead (`/mfano/<id>/`): template iliyopakiwa → builtin `msingi.html` → AI (kwa kubonyeza tu); sandbox CSP + noindex; picha za biashara yenyewe zinatumika (#28).
- Pipeline inaendeshwa na maombi (thread, mara 1 kwa dakika, lock ya DB) + UptimeRobot kila dak 5, kwa sababu Render free haina cron/worker.
- Tafuta: OSM kwa miji 25, ≤300 leads/siku, utafutaji 1 kila dak 5; Overture mara moja kwa mwezi (`overture_per_step` 20). Chains, benki, telecom na serikali zinarukwa.
- RLS bila policies kwa kila jedwali, kwa sababu Data API ya Supabase inatumia key ya umma.
- Manage inaona scan kupitia API pekee (hakuna DB ya pamoja) — sheria ya mmiliki ya bidhaa tofauti.

## 📐 Conventions
- Naming: snake_case (Python); majina ya URL/views kwa Kiswahili pale yalipo (`mfano`, `kiolezo`).
- Mtindo wa code: docstrings zinataja agizo la mmiliki na tarehe; tests kwenye `audits/tests_*.py`.
- Lugha ya UI: ukurasa wa scan ni Kiingereza (`lang="en"`); admin/ubao kwa Kiswahili (mfano "Ubao wa wateja", "Nimetuma"); rasimu kwa Kiingereza.
- Git workflow: branch → PR kwenda `main` → mmiliki anaunganisha (Render inadeploy main).
- Epuka: kutuma ujumbe kutoka seva; kuondoa SSRF guard; `batch_audit` kwenye Render; kutukana tovuti ya mtu kwenye rasimu (`OUTREACH_SYSTEM` inakataza); `CORS *`.

## ✅ Hali ilivyo sasa
Imekamilika:
- Salamu ya Mwaka Mpya 2027 (fataki + kadi, SW/EN, mara moja kwa kila kikao, inajifunga baada ya sekunde 8): `audits/static/jt/js/newyear.js`, inapakiwa na `templates/audits/scan.html` (si preview). Template inaipakia tarehe 1-7 Jan 2027 tu (saa za EAT, wiki 1 kwa ombi la mmiliki), JS inajizima 8 Jan 00:00 EAT; ondoa baada ya hapo.
- Ukurasa wa umma wa scan (bure: alama + matatizo 3; jina + WhatsApp/email = ripoti kamili, inakuwa Contact iliyothibitishwa)
- Picha ya simu yenye kila tatizo limewekwa alama (evidence), na sababu picha ikishindwa
- Pipeline ya nyuma: tafuta (OSM + Overture) → kagua → rasimu (EN) → posta ya Studio → tovuti ya mfano
- API za Manage (summary, pipeline, lead report/action, templates, upload ya tovuti ya mfano) + SSO ya Manage
Inaendelea:
- (hakuna kilichothibitishwa; angalia PR zilizo wazi kwenye GitHub)

## 🐛 Bugs zinazojulikana
- Hakuna iliyoandikwa bado.

## 🎯 Hatua zinazofuata (kwa kipaumbele)
1. Kupima kama leads zinageuka wateja (majibu / kazi) kwenye Manage → Wateja kabla ya kuongeza zaidi.
2. (Ongeza hatua mpya mmiliki akiamua.)

Ilisasishwa mwisho: 2026-12-31
