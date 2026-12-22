from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

from core.dbconfig import database_config

BASE_DIR = Path(__file__).resolve().parent.parent
env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")

DEV_SECRET_KEY = "dev-insecure-change-me"
SECRET_KEY = env("SECRET_KEY", default=DEV_SECRET_KEY)
DEBUG = env.bool("DEBUG", default=False)
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework.authtoken",
    "accounts",
    "tickets",
    "knowledge",
    "agents",
    "dashboard",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "loopdesk.urls"
WSGI_APPLICATION = "loopdesk.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "dashboard.context.shell",
            ]
        },
    }
]

# Postgres only: pgvector powers retrieval. docker-compose sets DATABASE_URL; Cloud SQL in production.
DATABASES = {"default": database_config(env)}
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=0)

AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = [
    "accounts.backends.EmailOrUsernameBackend",
    "django.contrib.auth.backends.ModelBackend",
]
LOGIN_URL = "/app/login/"
LOGIN_REDIRECT_URL = "/app/"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
]

LANGUAGE_CODE = "en-gb"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "accounts.authentication.APIKeyAuthentication",
        "rest_framework.authentication.TokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
}

# Celery: Redis broker, late acks so a crashed worker doesn't lose tickets.
CELERY_BROKER_URL = env("REDIS_URL", default="redis://localhost:6379/0")
CELERY_TASK_IGNORE_RESULT = True  # nobody reads task results; saves Redis ops and connections
CELERY_BROKER_POOL_LIMIT = env.int("CELERY_BROKER_POOL_LIMIT", default=4)
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_TIME_LIMIT = 120
CELERY_TIMEZONE = TIME_ZONE
CELERY_WORKER_HIJACK_ROOT_LOGGER = False  # keep our JSON log format inside the worker
CELERY_BEAT_SCHEDULE = {
    "sweep-stuck-tickets": {
        "task": "tickets.tasks.sweep_stuck_tickets",
        "schedule": 300.0,
    },
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"json": {"()": "core.logging.JsonFormatter"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "json"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", default="INFO")},
}

# --- AI providers -------------------------------------------------------------------------
# "fake" and "hash" need no API keys: deterministic, used for tests, CI and offline demos.
LLM_PROVIDER = env("LLM_PROVIDER", default="fake")  # fake | anthropic | groq
LLM_MODEL = env("LLM_MODEL", default="")  # blank = sensible default per provider
ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY", default="")
GROQ_API_KEY = env("GROQ_API_KEY", default="")
EMBEDDING_PROVIDER = env("EMBEDDING_PROVIDER", default="hash")  # hash | openai
OPENAI_API_KEY = env("OPENAI_API_KEY", default="")

# Agent decision rules
AUTO_RESOLVE_THRESHOLD = env.float("AUTO_RESOLVE_THRESHOLD", default=0.85)
MIN_RETRIEVAL_SCORE = env.float("MIN_RETRIEVAL_SCORE", default=0.15)

# --- Production behind Cloud Run's TLS-terminating proxy ---
USE_TLS_PROXY = env.bool("USE_TLS_PROXY", default=False)
if USE_TLS_PROXY:
    if SECRET_KEY == DEV_SECRET_KEY:
        raise ImproperlyConfigured("Set a real SECRET_KEY when USE_TLS_PROXY is enabled")
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 3600

# Shared secret for POST /internal/loop (the scheduled GitHub Action). Empty = endpoint disabled.
LOOP_TOKEN = env("LOOP_TOKEN", default="")
