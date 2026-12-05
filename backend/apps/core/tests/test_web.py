"""Hosting everything as one service: files, app addresses, headers, other sites, visitor addresses, scheduled jobs
and the settings used on Render."""
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.test import RequestFactory

from apps.core import scheduler, web

INDEX = ('<!doctype html><html><head><meta name="description" content="x"><title>T</title></head>'
         '<body><div id="root"></div></body></html>')
SITE = "https://ntshotel.onrender.com"


@pytest.fixture
def site(settings, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(INDEX, encoding="utf-8")
    (dist / "assets" / "app-1.js").write_text("x" * 2000, encoding="utf-8")
    (dist / "logo.png").write_bytes(b"png")
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    settings.FRONTEND_DIST = dist
    settings.FRONTEND_URL = settings.BACKEND_URL = SITE
    settings.CORS_ALLOWED_ORIGINS = settings.CSRF_TRUSTED_ORIGINS = [SITE]
    settings.SECURE_SSL_REDIRECT = False
    return settings


def test_built_files_are_served_and_nothing_outside_them(client, site):
    script = client.get("/assets/app-1.js", HTTP_ACCEPT_ENCODING="gzip")
    assert script.status_code == 200 and script["Content-Encoding"] == "gzip"
    assert "immutable" in script["Cache-Control"] and script["Content-Type"] == "text/javascript"
    again = client.get("/assets/app-1.js", HTTP_IF_NONE_MATCH=script["ETag"])
    assert again.status_code == 304
    assert client.get("/logo.png")["Cross-Origin-Resource-Policy"] == "cross-origin"
    for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/..%5c..%5csecret.txt"):
        assert b"secret" not in client.get(path).content
    assert client.get("/healthz", HTTP_HOST="anything.example").content == b"ok"


def test_app_addresses_get_the_app_and_stay_out_of_search(client, site):
    for path in ("/login", "/reset-password?token=t", "/activate", "/app", "/app/reservations",
                 "/hotels/demo/my-bookings", "/q/abc"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "noindex" in response["X-Robots-Tag"] and b"noindex" in response.content
    assert client.get("/nothing-here").status_code == 404
    assert client.get("/api/v1/nothing/").status_code == 404
    assert b'id="root"' not in client.get("/api/v1/nothing/").content
    moved = client.get("/privacy/")
    assert moved.status_code == 301 and moved["Location"] == "/privacy"


@pytest.mark.django_db
def test_the_public_home_page_describes_itself(client, site):
    site.GOOGLE_SITE_VERIFICATION = "abc123"
    html = client.get("/").content.decode()
    assert f'<link rel="canonical" href="{SITE}/">' in html
    assert f'content="{SITE}/og-image.png"' in html and 'content="abc123"' in html
    data = json.loads(html.split('<script type="application/ld+json">')[1].split("</script>")[0])
    assert {item["@type"] for item in data["@graph"]} == {"Organization", "WebSite", "SoftwareApplication"}


def test_browser_security_headers(client, site):
    headers = client.get("/login")
    policy = headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in policy and "object-src 'none'" in policy
    assert "wss://ntshotel.onrender.com" in policy
    assert "'unsafe-inline'" not in policy.split("script-src")[1].split(";")[0]
    assert headers["X-Frame-Options"] == "DENY" and headers["Cross-Origin-Resource-Policy"] == "same-origin"


@pytest.mark.django_db
def test_writes_from_other_sites_are_refused(client, site):
    site.ENFORCE_SAME_ORIGIN = True
    url, body = "/api/v1/auth/login/", {"email": "a@b.test", "password": "wrong-wrong"}

    def send(**headers):
        return client.post(url, body, content_type="application/json", **headers)

    for headers in ({"HTTP_ORIGIN": "https://evil.example"}, {"HTTP_ORIGIN": "null"},
                    {"HTTP_ORIGIN": "https://other.onrender.com"}, {"HTTP_SEC_FETCH_SITE": "cross-site"}):
        refused = send(**headers)
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "cross_origin", headers
    for headers in ({"HTTP_ORIGIN": SITE}, {}):
        assert send(**headers).json().get("error", {}).get("code") != "cross_origin"
    # the payment provider calls from its own site and proves itself with a signature instead
    hook = client.post("/api/v1/webhooks/monime/", "{}", content_type="application/json",
                       HTTP_ORIGIN="https://api.monime.io")
    assert b"cross_origin" not in hook.content
    preflight = client.options(url, HTTP_ORIGIN="https://evil.example", HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST")
    assert "Access-Control-Allow-Origin" not in preflight


def test_the_websocket_is_for_this_site_only(site):
    from config.asgi import same_origin_only

    site.ENFORCE_SAME_ORIGIN = True
    reached, sent = [], []

    async def app(scope, receive, send):
        reached.append(scope)

    async def send(message):
        sent.append(message)

    guard = same_origin_only(app)
    for origin in (b"https://evil.example", b""):
        asyncio.run(guard({"headers": [(b"origin", origin)]}, None, send))
    assert not reached and [m["code"] for m in sent] == [4403, 4403]
    asyncio.run(guard({"headers": [(b"origin", SITE.encode())]}, None, send))
    assert len(reached) == 1


def test_a_visitor_cannot_choose_their_own_address(settings):
    seen = []
    middleware = web.ClientIPMiddleware(lambda request: seen.append(
        (request.META.get("HTTP_X_FORWARDED_FOR"), request.META["REMOTE_ADDR"])))
    factory = RequestFactory()
    settings.CLIENT_IP_HEADER = "CF-Connecting-IP"
    middleware(factory.get("/", HTTP_X_FORWARDED_FOR="6.6.6.6, 1.2.3.4", HTTP_CF_CONNECTING_IP="9.9.9.9"))
    middleware(factory.get("/", HTTP_X_FORWARDED_FOR="6.6.6.6, 1.2.3.4"))
    settings.CLIENT_IP_HEADER = ""
    middleware(factory.get("/", HTTP_X_FORWARDED_FOR="6.6.6.6"))
    assert seen == [("9.9.9.9", "9.9.9.9"), ("1.2.3.4", "1.2.3.4"), ("6.6.6.6", "127.0.0.1")]


def test_scheduled_jobs_run_when_due_and_one_failure_does_not_stop_the_rest(settings, monkeypatch):
    ran = []
    monkeypatch.setattr(scheduler, "close_old_connections", lambda: None)
    monkeypatch.setattr("apps.payments.tasks.expire_holds", lambda: ran.append("holds"))

    def broken():
        raise RuntimeError("x")

    monkeypatch.setattr("apps.reservations.tasks.send_reminders", broken)
    settings.CELERY_BEAT_SCHEDULE = {
        "reminders": {"task": "apps.reservations.tasks.send_reminders", "schedule": 3600.0},
        "holds": {"task": "apps.payments.tasks.expire_holds", "schedule": 60.0},
    }
    last = {}
    for now in (1000.0, 1060.0, 1300.0):  # holds are not run more than once in five minutes
        scheduler.run_due(last, now)
    assert ran == ["holds", "holds"]


@pytest.mark.parametrize("local", [True, False])
def test_on_render_links_and_protections_point_at_the_hosted_site(local):
    """A fresh process, as settings are read once. Values copied from a development .env must not survive."""
    code = ("import json; from django.conf import settings as s; print(json.dumps([s.DEBUG, s.FRONTEND_URL, "
            "s.BACKEND_URL, s.ALLOWED_HOSTS, s.CORS_ALLOWED_ORIGINS, s.CSRF_TRUSTED_ORIGINS, s.AUTH_COOKIE_SECURE, "
            "s.ENFORCE_SAME_ORIGIN, s.RUN_SCHEDULER, s.CELERY_TASK_ALWAYS_EAGER, s.SECURE_SSL_REDIRECT]))")
    address = "http://localhost:5173" if local else ""
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings", "RENDER": "true", "DEBUG": "True",
           "DJANGO_SECRET_KEY": "k" * 50, "FRONTEND_URL": address, "BACKEND_URL": address, "ALLOWED_HOSTS": "",
           "CORS_ALLOWED_ORIGINS": address, "CSRF_TRUSTED_ORIGINS": "", "REDIS_URL": "", "DATABASE_URL": "",
           "RENDER_EXTERNAL_URL": "", "RENDER_EXTERNAL_HOSTNAME": "ntshotel.onrender.com", "RUN_SCHEDULER": "True",
           "HAS_CELERY_WORKER": "False", "ENFORCE_SAME_ORIGIN": "True", "SECURE_SSL_REDIRECT": "True"}
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True,
                         cwd=Path(__file__).resolve().parents[3], check=True).stdout
    debug, front, back, hosts, cors, csrf, cookie, same, jobs, eager, ssl = json.loads(out.splitlines()[-1])
    assert (debug, front, back) == (False, SITE, SITE)
    assert "ntshotel.onrender.com" in hosts and "testserver" not in hosts
    assert cors == [SITE] and csrf == [SITE]
    assert cookie and same and jobs and eager and ssl
