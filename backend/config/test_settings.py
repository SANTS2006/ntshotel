"""Test settings: real Neon PostgreSQL (separate `test_<name>` database created by Django), but no external side effects."""

from .settings import *  # noqa: F401,F403
from .settings import BASE_DIR, DATABASES, env

_direct = env("DIRECT_DATABASE_URL", default="") or env("DATABASE_URL", default="")
if _direct:
    DATABASES["default"] = env.db_url_config(_direct)
    DATABASES["default"]["CONN_MAX_AGE"] = 0  # no pooling: tests use threads + row locks
    # A slow link can stall a test-database migration long enough for Neon to drop the open transaction.
    DATABASES["default"].setdefault("OPTIONS", {}).update(
        {"options": "-c idle_in_transaction_session_timeout=0", "keepalives": 1, "keepalives_idle": 30,
         "keepalives_interval": 10, "keepalives_count": 5})
    DATABASES["default"]["TEST"] = {"NAME": "test_hostel_pms"}  # unique, so other projects can't drop it

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}
CELERY_BROKER_URL = "memory://"
BACKUP_STORAGE = "local"
R2_ACCOUNT_ID = ""
CELERY_RESULT_BACKEND = "cache+memory://"
CELERY_TASK_ALWAYS_EAGER = True
MONIME_ACCESS_TOKEN, MONIME_SPACE_ID = "test-key", "spc-test"   # provider calls are always mocked in tests
MONIME_WEBHOOK_SECRET = "test-webhook-secret-0123456789abcdef"
BREVO_API_KEY = ""          # never send real email from tests
BREVO_SMS_SENDER = BREVO_WHATSAPP_SENDER = ""
BREVO_WHATSAPP_TEMPLATE_ID = 0
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},  # never upload to Cloudinary from tests
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.Argon2PasswordHasher"]
