import os
from pathlib import Path

import dj_database_url
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

# Read .env before anything below touches os.environ. Without this every
# setting silently falls back to its production default and runserver refuses
# to start because ALLOWED_HOSTS is empty.
load_dotenv(BASE_DIR / ".env")

SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-change-me")
DEBUG = os.environ.get("DEBUG", "False").lower() == "true"

ALLOWED_HOSTS = [h for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h]
if DEBUG:
    ALLOWED_HOSTS += ["localhost", "127.0.0.1"]
if render_host := os.environ.get("RENDER_EXTERNAL_HOSTNAME"):
    ALLOWED_HOSTS.append(render_host)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework.authtoken",
    "corsheaders",
    "audits",
]

MIDDLEWARE = [
    "config.middleware.ServerTimingMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "audits.lead_pipeline.PipelineKickMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.debug",
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "audits.manage_sso.context",
    ]},
}]

WSGI_APPLICATION = "config.wsgi.application"

# Supabase in production, SQLite locally so you can work without a network.
DATABASE_URL = os.environ.get("DATABASE_URL", "")
if DATABASE_URL:
    DATABASES = {"default": dj_database_url.parse(
        DATABASE_URL, conn_max_age=600, ssl_require=True)}
else:
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{v}"}
    for v in ("UserAttributeSimilarityValidator", "MinimumLengthValidator",
              "CommonPasswordValidator", "NumericPasswordValidator")
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Africa/Dar_es_Salaam"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# Manifest storage needs collectstatic to have run, which breaks a fresh
# runserver. Only switch it on in production.
if not DEBUG:
    STATICFILES_STORAGE = "whitenoise.storage.CompressedManifestStaticFilesStorage"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.TokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
}

# Only JamiiTek's dashboard should be able to call the internal API from a browser.
CORS_ALLOWED_ORIGINS = [
    o for o in os.environ.get("CORS_ALLOWED_ORIGINS", "").split(",") if o
]

# Shared secret for the read-only admin API used by JamiiTek Manage
# (audits/admin_api.py). Empty = the endpoint answers 404.
JAMIITEK_ADMIN_KEY = os.environ.get("JAMIITEK_ADMIN_KEY", "")

# Kuingia admin kwa akaunti ya JamiiTek Manage (audits/manage_sso.py). Siri tofauti
# na JAMIITEK_ADMIN_KEY; thamani ile ile iwe LEADSCOUT_SSO_SECRET kwenye Render ya
# JamiiTek. Tupu = kitufe hakionekani na /sso/manage/ inajibu 404.
MANAGE_SSO_SECRET = os.environ.get("MANAGE_SSO_SECRET", "")
MANAGE_SSO_URL = os.environ.get("MANAGE_SSO_URL", "https://www.jamiitek.com/manage/sso/scan/")
MANAGE_SSO_AUDIENCE = "scan"

# --- Background lead pipeline (audits/lead_pipeline.py) ---------------------
# Any request (the uptime monitor's ping is enough) may start a small step.
# Turn it off with PIPELINE_AUTORUN=false; cities, limits and the on/off switch
# live in the admin under "Pipeline settings".
import sys  # noqa: E402
PIPELINE_AUTORUN = (os.environ.get("PIPELINE_AUTORUN", "true").lower() == "true"
                    and "test" not in sys.argv[1:2])
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "https://scan.jamiitek.co.tz")
# JamiiTek Studio makes the sample posters. Empty = no posters.
STUDIO_PITCH_URL = os.environ.get("STUDIO_PITCH_URL", "")
STUDIO_PITCH_KEY = os.environ.get("STUDIO_PITCH_KEY", "")
# Monthly copy of Tanzanian businesses from Overture Maps (audits/overture_feed.py).
OVERTURE_AUTOIMPORT = PIPELINE_AUTORUN and os.environ.get("OVERTURE_AUTOIMPORT", "true").lower() == "true"

# --- Engine configuration --------------------------------------------------
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
PAGESPEED_API_KEY = os.environ.get("PAGESPEED_API_KEY", "")
OUTREACH_SENDER_NAME = os.environ.get("OUTREACH_SENDER_NAME", "")

# Contact details shown on the public scanner. Kept in settings so the number
# lives in one place instead of being hardcoded across templates.
CONTACT_WHATSAPP = os.environ.get("CONTACT_WHATSAPP", "255750910158")
CONTACT_EMAIL = os.environ.get("CONTACT_EMAIL", "info@jamiitek.com")
CONTACT_NAME = os.environ.get("CONTACT_NAME", "JamiiTek")
SCAN_RATE_LIMIT_PER_HOUR = int(os.environ.get("SCAN_RATE_LIMIT_PER_HOUR", "12"))

# The public site: how many top issues a visitor sees before leaving details.
SCAN_FREE_ISSUES = int(os.environ.get("SCAN_FREE_ISSUES", "3"))
SCAN_UNLOCK_LIMIT_PER_HOUR = int(os.environ.get("SCAN_UNLOCK_LIMIT_PER_HOUR", "10"))

# Sessions are only used by the admin. Reading them from memory first saves a
# database round trip on every admin page; the database copy survives restarts.
SESSION_ENGINE = "django.contrib.sessions.backends.cached_db"

CACHES = {"default": {
    "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    "LOCATION": "leadscout",
}}

if not DEBUG:
    SECURE_SSL_REDIRECT = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    CSRF_TRUSTED_ORIGINS = [
        f"https://{h}" for h in ALLOWED_HOSTS if h and not h.startswith(".")
    ]

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {"audits": {"level": "DEBUG" if DEBUG else "INFO"}},
}
