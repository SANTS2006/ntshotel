"""Django settings. All secrets/integrations come from environment variables."""
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

import environ

BASE_DIR = Path(__file__).resolve().parent.parent
env = environ.Env(DEBUG=(bool, False))
environ.Env.read_env(BASE_DIR / ".env")

# Render sets RENDER=true. There DEBUG is always off and a "localhost" value copied from a development .env is ignored.
HOSTED = env.bool("RENDER", default=False)
HOSTED_URL = (env("RENDER_EXTERNAL_URL", default="") or "https://ntshotel.onrender.com").rstrip("/")


def _is_local(url):
    return urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1")


def _site_url(name, local):
    """The address put into emails, links and sitemaps."""
    value = env(name, default="").rstrip("/")
    if HOSTED and (not value or _is_local(value)):
        return HOSTED_URL
    return value or local


DEBUG = False if HOSTED else env("DEBUG")
SECRET_KEY = env("DJANGO_SECRET_KEY", default="" if not DEBUG else "insecure-dev-key-change-me-0123456789abcdef")
if not SECRET_KEY:
    raise RuntimeError("DJANGO_SECRET_KEY must be set when DEBUG is false.")
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1", "testserver"])

PLATFORM_NAME = env("PLATFORM_NAME", default="NTS Hospitality Hub")
FRONTEND_URL = _site_url("FRONTEND_URL", "http://localhost:5173")
# where the built front end is, for the prerendered public pages
FRONTEND_DIST = env("FRONTEND_DIST", default="") or str(BASE_DIR.parent / "frontend" / "dist")
# Shown on the platform's public website. Empty values are left off the page.
PLATFORM_CONTACT_EMAIL = env("PLATFORM_CONTACT_EMAIL", default="")
PLATFORM_INVOICE_PREFIX = env("PLATFORM_INVOICE_PREFIX", default="NTS")  # numbers hotels' invoices from the platform
PLATFORM_MONIME_FINANCIAL_ACCOUNT_ID = env("PLATFORM_MONIME_FINANCIAL_ACCOUNT_ID", default="")  # where subscription payments land; never a hotel's
BILLING_GRACE_DAYS = env.int("BILLING_GRACE_DAYS", default=0)  # days after the due date before an unpaid hotel is suspended
PLATFORM_CONTACT_PHONE = env("PLATFORM_CONTACT_PHONE", default="")
PLATFORM_WHATSAPP = env("PLATFORM_WHATSAPP", default="")
PLATFORM_PRICING_TEXT = env("PLATFORM_PRICING_TEXT", default="")
BACKEND_URL = _site_url("BACKEND_URL", "http://localhost:8000")
if HOSTED:
    _hosts = [env("RENDER_EXTERNAL_HOSTNAME", default=""), urlsplit(FRONTEND_URL).hostname,
              urlsplit(BACKEND_URL).hostname]
    ALLOWED_HOSTS = sorted({h for h in [*ALLOWED_HOSTS, *_hosts] if h and h not in ("testserver",)})

INSTALLED_APPS = [
    "daphne",  # makes runserver serve ASGI (HTTP + WebSockets)
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "corsheaders",
    "drf_spectacular",
    "channels",
    "apps.core",
    "apps.audit_logs",
    "apps.tenants",
    "apps.accounts",
    "apps.notifications",
    "apps.rooms",
    "apps.reservations",
    "apps.frontdesk",
    "apps.payments",
    "apps.operations",
    "apps.restaurant",
    "apps.events",
    "apps.cashiering",
    "apps.guestcare",
    "apps.hr",
    "apps.payroll",
    "apps.inventory",
    "apps.marketing",
    "apps.reports",
    "apps.backups",
]

MIDDLEWARE = [
    "apps.core.web.HealthCheckMiddleware",
    "apps.core.web.ClientIPMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "apps.core.web.SecurityHeadersMiddleware",
    "apps.core.web.StaticFilesMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "apps.core.web.SameOriginMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
    ]},
}]
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# --- Database: Neon PostgreSQL via DATABASE_URL. SQLite fallback is for local logic tests only.
if env("DATABASE_URL", default=""):
    DATABASES = {"default": env.db("DATABASE_URL")}
    DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=60)
    DATABASES["default"]["CONN_HEALTH_CHECKS"] = True
else:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / env("SQLITE_NAME", default="db.sqlite3")}}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Cache / Redis
REDIS_URL = env("REDIS_URL", default="")
if HOSTED and REDIS_URL and _is_local(REDIS_URL):
    REDIS_URL = ""
# Free hosting has no worker process: tasks run in the web request and scheduled jobs in a thread of the web process.
HAS_CELERY_WORKER = env.bool("HAS_CELERY_WORKER", default=False)
RUN_SCHEDULER = env.bool("RUN_SCHEDULER", default=HOSTED and not HAS_CELERY_WORKER)
if REDIS_URL:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL}}
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

# Live notifications. Without Redis the layer is per-process: fine for local development, not for production.
CHANNEL_LAYERS = {"default": (
    {"BACKEND": "channels_redis.core.RedisChannelLayer", "CONFIG": {"hosts": [REDIS_URL]}} if REDIS_URL
    else {"BACKEND": "channels.layers.InMemoryChannelLayer"})}

# --- Celery
CELERY_BROKER_URL = REDIS_URL or "memory://"
CELERY_RESULT_BACKEND = REDIS_URL or "cache+memory://"
CELERY_TASK_ALWAYS_EAGER = (True if HOSTED and not HAS_CELERY_WORKER
                            else env.bool("CELERY_TASK_ALWAYS_EAGER", default=not REDIS_URL))
CELERY_TASK_ACKS_LATE = True

# --- Backups (encrypted with BACKUP_ENCRYPTION_KEY, a Fernet key)
R2_ACCOUNT_ID = env("R2_ACCOUNT_ID", default="")
R2_ACCESS_KEY_ID = env("R2_ACCESS_KEY_ID", default="")
R2_SECRET_ACCESS_KEY = env("R2_SECRET_ACCESS_KEY", default="")
R2_BUCKET = env("R2_BUCKET", default="")
BACKUP_ENCRYPTION_KEY = env("BACKUP_ENCRYPTION_KEY", default="")
BACKUP_STORAGE = env("BACKUP_STORAGE", default="r2")  # r2 | local (development only)
BACKUP_LOCAL_DIR = env("BACKUP_LOCAL_DIR", default=str(BASE_DIR / "backup_archives"))
BACKUP_RETENTION_DAYS = env.int("BACKUP_RETENTION_DAYS", default=30)

CELERY_BEAT_SCHEDULE = {
    "nightly-backup": {"task": "apps.backups.tasks.nightly_backup", "schedule": 24 * 60 * 60},
    "guest-data-retention": {"task": "apps.guestcare.tasks.apply_guest_retention", "schedule": 24 * 60 * 60},
    "guest-reminders": {"task": "apps.reservations.tasks.send_reminders", "schedule": 60 * 60},
    "billing-cycle": {"task": "apps.tenants.billing.run_cycle_task", "schedule": 6 * 60 * 60},
    "expire-booking-holds": {"task": "apps.payments.tasks.expire_holds", "schedule": 60.0},
    "reconcile-payments": {"task": "apps.payments.tasks.reconcile_pending_payments", "schedule": 300.0},
}

# --- Google sign-in (OAuth client id of type "Web application"; empty = off)
# Google sign-in needs only the client id (no client secret is used anywhere)
GOOGLE_CLIENT_ID = env("GOOGLE_OAUTH_CLIENT_ID", default="") or env("GOOGLE_CLIENT_ID", default="")

# --- Monime (mobile money / online payments)
MONIME_ACCESS_TOKEN = env("MONIME_ACCESS_TOKEN", default="")
MONIME_SPACE_ID = env("MONIME_SPACE_ID", default="")
MONIME_WEBHOOK_SECRET = env("MONIME_WEBHOOK_SECRET", default="")
PURGE_AFTER_DAYS = env.int("PURGE_AFTER_DAYS", default=30)  # how long a deleted hotel waits before it can be permanently erased
MONIME_CREDENTIALS_KEY = env("MONIME_CREDENTIALS_KEY", default="")  # a Fernet key: encrypts hotels' own Monime credentials at rest

# --- Auth
AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = ["apps.accounts.backends.TenantEmailBackend"]
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["apps.accounts.platform_access.PlatformAwareJWT"],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
        "apps.core.permissions.PasswordChangeNotPending",
    ],
    "DEFAULT_PAGINATION_CLASS": "apps.core.pagination.StandardPagination",
    "PAGE_SIZE": 25,
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.AnonRateThrottle", "rest_framework.throttling.UserRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {"anon": "60/min", "user": "600/min", "auth": "10/min", "refresh": "240/min", "phone_code": "5/hour", "platform_access": env("PLATFORM_ACCESS_RATE", default="5/hour"), "qr": "20/min", "message": "10/hour"},
    "EXCEPTION_HANDLER": "apps.core.exceptions.api_exception_handler",
}
SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=env.int("JWT_ACCESS_MINUTES", default=10)),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=env.int("JWT_REFRESH_DAYS", default=7)),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
    "CHECK_REVOKE_TOKEN": True,  # changing the password ends existing sessions
}
SPECTACULAR_SETTINGS = {
    "TITLE": "NTS Hospitality Hub API", "VERSION": "1.0.0", "SERVE_INCLUDE_SCHEMA": False,
    "DESCRIPTION": "Send `Authorization: Bearer <access token>`. Errors are returned as "
                   "`{\"error\": {\"code\": ..., \"detail\": ...}}`; records of another hotel answer 404.",
    "ENUM_NAME_OVERRIDES": {  # stable names for choice sets that share a field name
        "HotelCategory": "apps.tenants.models.Tenant.Category",
        "RequestKind": "apps.operations.models.ServiceRequest.Kind",
        "StockMovementKind": "received issued damaged expired adjustment".split(),
        "PayComponentKind": "earning deduction".split(),
        "PaymentMethod": "cash bank_transfer mobile_money card".split(),
        "HotelStatus": "apps.tenants.models.Tenant.Status",
        "PlatformWithdrawalStatus": "apps.tenants.models.PlatformWithdrawal.Status",
        "PlatformRole": "super admin finance support".split(),
        "BillingInvoiceStatus": "apps.tenants.models.BillingInvoice.Status",
        "SubscriptionStatus": "apps.tenants.models.Subscription.Status",
        "BillingPaymentStatus": "apps.tenants.models.BillingPayment.Status",
        "EventStatus": "apps.events.models.EventBooking.Status",
        "PaymentOptionEnum": "pay_at_hotel deposit full non_refundable".split(),
        "RequestStatus": "apps.operations.models.ServiceRequest.Status",
        "OrderStatus": "apps.restaurant.models.Order.Status",
        "RoomStatus": "apps.rooms.models.Room.Status",
        "GroupKind": "apps.reservations.models.GroupBooking.Kind",
    },
}

# --- Login throttling / onboarding
LOGIN_MAX_ATTEMPTS = env.int("LOGIN_MAX_ATTEMPTS", default=5)
LOGIN_LOCKOUT_SECONDS = env.int("LOGIN_LOCKOUT_SECONDS", default=900)
INVITATION_TTL_HOURS = env.int("INVITATION_TTL_HOURS", default=48)
TEMP_PASSWORD_TTL_HOURS = env.int("TEMP_PASSWORD_TTL_HOURS", default=48)
PASSWORD_RESET_TTL_MINUTES = env.int("PASSWORD_RESET_TTL_MINUTES", default=30)
JWT_ACCESS_MINUTES = env.int("JWT_ACCESS_MINUTES", default=10)
MFA_ENCRYPTION_KEY = env("MFA_ENCRYPTION_KEY", default="")  # empty = derived from SECRET_KEY
REQUIRE_PLATFORM_ADMIN_TWO_STEP = env.bool("REQUIRE_PLATFORM_ADMIN_TWO_STEP", default=False)
# The refresh-token cookie. The web app and the API must be served from the same site.
AUTH_COOKIE_SECURE = True if HOSTED else env.bool("AUTH_COOKIE_SECURE", default=not DEBUG)
AUTH_COOKIE_SAMESITE = env("AUTH_COOKIE_SAMESITE", default="Strict")
# How long a just-spent refresh token is accepted again if its replacement never reached the browser. 0 = never.
REFRESH_REUSE_SECONDS = env.int("REFRESH_REUSE_SECONDS", default=20)

# --- Brevo (transactional email)
BREVO_API_KEY = env("BREVO_API_KEY", default="")
BREVO_SENDER_EMAIL = env("BREVO_SENDER_EMAIL", default="no-reply@example.com")
BREVO_SENDER_NAME = env("BREVO_SENDER_NAME", default=PLATFORM_NAME)
# Notification copies by text. Leave empty to keep a channel off. Brevo charges per message.
BREVO_SMS_SENDER = env("BREVO_SMS_SENDER", default="")  # up to 11 letters/digits, or a number up to 15 digits
BREVO_WHATSAPP_SENDER = env("BREVO_WHATSAPP_SENDER", default="")  # the number connected to WhatsApp in Brevo
BREVO_WHATSAPP_TEMPLATE_ID = env.int("BREVO_WHATSAPP_TEMPLATE_ID", default=0)  # an approved template without variables
NOTIFICATION_DAILY_PAID_LIMIT = env.int("NOTIFICATION_DAILY_PAID_LIMIT", default=20)  # SMS + WhatsApp per person

# --- CORS / security
CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[FRONTEND_URL])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])
if HOSTED:  # the site's own address and anything else deliberately listed; never a development one
    CORS_ALLOWED_ORIGINS = sorted({FRONTEND_URL, *(o for o in CORS_ALLOWED_ORIGINS if not _is_local(o))})
    CSRF_TRUSTED_ORIGINS = sorted({FRONTEND_URL, BACKEND_URL, *(o for o in CSRF_TRUSTED_ORIGINS if not _is_local(o))})
# writes sent by a browser from any other site are refused (apps/core/web.py)
ENFORCE_SAME_ORIGIN = env.bool("ENFORCE_SAME_ORIGIN", default=not DEBUG)
# the request header in which the hosting proxy gives the visitor's real address; empty trusts X-Forwarded-For
CLIENT_IP_HEADER = env("CLIENT_IP_HEADER", default="CF-Connecting-IP" if HOSTED else "")
SECURE_REFERRER_POLICY = "no-referrer"  # a secret address must never leak through a Referer header
# the platform admin area's secret address: how long an unused one lives, how long a signed-in one lasts, how many wrong guesses are tolerated
PLATFORM_ACCESS_LOGIN_MINUTES = env.int("PLATFORM_ACCESS_LOGIN_MINUTES", default=15)
PLATFORM_ACCESS_SESSION_MINUTES = env.int("PLATFORM_ACCESS_SESSION_MINUTES", default=480)
PLATFORM_ACCESS_MAX_MISSES = env.int("PLATFORM_ACCESS_MAX_MISSES", default=20)
from corsheaders.defaults import default_headers  # noqa: E402
CORS_ALLOW_HEADERS = [*default_headers, "x-platform-access", "x-requested-with"]
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin-allow-popups"  # Google sign-in opens a window
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = CSRF_COOKIE_SAMESITE = "Strict"
if not DEBUG:
    SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=True)
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# --- Cloudinary (image uploads). Falls back to local disk when credentials are absent (local dev only).
CLOUDINARY_CLOUD_NAME = env("CLOUDINARY_CLOUD_NAME", default="")
CLOUDINARY_API_KEY = env("CLOUDINARY_API_KEY", default="")
CLOUDINARY_API_SECRET = env("CLOUDINARY_API_SECRET", default="")
_default_storage = ("apps.core.storage.CloudinaryImageStorage"
                    if CLOUDINARY_CLOUD_NAME and CLOUDINARY_API_KEY and CLOUDINARY_API_SECRET
                    else "django.core.files.storage.FileSystemStorage")
STORAGES = {
    "default": {"BACKEND": _default_storage},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

LOGGING = {
    "version": 1, "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
