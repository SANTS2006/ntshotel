"""What a web server in front of Django would normally do, for hosting the whole system as one service: serve the built
front end, set browser security headers, find the real visitor address and refuse writes from other sites."""
import gzip
import mimetypes
import re
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpResponse, HttpResponseNotModified, HttpResponsePermanentRedirect, JsonResponse
from django.urls import Resolver404, resolve
from django.views.decorators.http import require_safe

SAFE = ("GET", "HEAD", "OPTIONS", "TRACE")
# Monime calls these from its own pages and servers; each proves itself another way (signature, or changes nothing)
FROM_ELSEWHERE = ("/api/v1/webhooks/", "/api/v1/payments/monime/return/")
TYPES = {".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".svg": "image/svg+xml",
         ".json": "application/json", ".webmanifest": "application/manifest+json", ".png": "image/png",
         ".webp": "image/webp", ".ico": "image/x-icon", ".txt": "text/plain", ".woff2": "font/woff2"}
COMPRESSIBLE = {".js", ".css", ".html", ".svg", ".json", ".webmanifest", ".txt", ".map"}
# addresses the app draws itself and that search engines should not keep
APP_ROUTES = re.compile(r"^(app(/.*)?|account|login|activate|forgot-password|reset-password|q/[^/]+"
                        r"|hotels/[-\w]+/(dashboard|my-bookings|payment/[^/]+))/?$")
_zipped = {}


def origin_of(url):
    parts = urlsplit(url or "")
    return f"{parts.scheme}://{parts.netloc}".lower() if parts.scheme and parts.netloc else ""


def allowed_origins():
    urls = [settings.FRONTEND_URL, settings.BACKEND_URL, *settings.CORS_ALLOWED_ORIGINS, *settings.CSRF_TRUSTED_ORIGINS]
    return {origin_of(u) for u in urls} - {""}


class HealthCheckMiddleware:
    """Answers the host's health probe before host-name and HTTPS rules, which such probes need not meet."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path == "/healthz":
            return HttpResponse("ok", content_type="text/plain")
        return self.get_response(request)


class ClientIPMiddleware:
    """Sign-in lockout and rate limits are per visitor address. Behind a proxy that only appends to X-Forwarded-For,
    a visitor could write their own address there, so it is replaced with what the proxy itself saw."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        name = settings.CLIENT_IP_HEADER
        if name:
            seen = request.META.get("HTTP_" + name.upper().replace("-", "_"), "").strip()
            if not seen:  # the last entry is the one the nearest proxy added
                seen = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[-1].strip()
            if seen:
                request.META["HTTP_X_FORWARDED_FOR"] = request.META["REMOTE_ADDR"] = seen
        return self.get_response(request)


class SecurityHeadersMiddleware:
    """Content-Security-Policy and friends: only our own scripts run, nobody may frame the site."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        script = "'self' https://accounts.google.com/gsi/client"
        style = "'self' 'unsafe-inline' https://accounts.google.com/gsi/style"
        if request.path.startswith("/api/docs"):  # the API reference page loads its viewer from a CDN
            script += " 'unsafe-inline' https://cdn.jsdelivr.net"
            style += " https://cdn.jsdelivr.net"
        socket = origin_of(settings.FRONTEND_URL).replace("http", "ws", 1)
        policy = [
            "default-src 'self'", f"script-src {script}", f"style-src {style}", "img-src 'self' data: blob: https:",
            "font-src 'self' data:", f"connect-src 'self' {socket} https://accounts.google.com/gsi/",
            "frame-src https://accounts.google.com/gsi/", "object-src 'none'", "base-uri 'self'", "form-action 'self'",
            "frame-ancestors 'none'",
        ]
        if not settings.DEBUG:
            policy.append("upgrade-insecure-requests")
        response.headers.setdefault("Content-Security-Policy", "; ".join(policy))
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()")
        response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        return response


class SameOriginMiddleware:
    """Refuses a request that changes something if a browser says it came from another site. This is on top of the
    bearer token, the SameSite cookie and the header the refresh call requires."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (settings.ENFORCE_SAME_ORIGIN and request.method not in SAFE and request.path.startswith("/api/")
                and not request.path.startswith(FROM_ELSEWHERE) and self._foreign(request)):
            return JsonResponse({"error": {"code": "cross_origin", "detail": "Requests from other sites are refused."}},
                                status=403)
        return self.get_response(request)

    def _foreign(self, request):
        sent = request.headers.get("Origin")
        if sent is None:  # not a browser, or an old one; browsers that omit Origin may still say where it came from
            return request.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site")
        own = f"{request.scheme}://{request.get_host()}".lower()
        return sent.lower() not in allowed_origins() | {own}


def _file(root, relative):
    root = Path(root).resolve()
    try:
        path = (root / relative).resolve()
        return path if path.is_relative_to(root) and path.is_file() else None
    except (OSError, ValueError):
        return None


class StaticFilesMiddleware:
    """The built front end and Django's collected static files. index.html is left to the views."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method in ("GET", "HEAD") and not request.path.startswith(("/api/", "/ws/", "/media/")):
            name = request.path.lstrip("/")
            root, immutable = settings.FRONTEND_DIST, name.startswith("assets/")
            if name.startswith("static/"):
                root, name = settings.STATIC_ROOT, name[len("static/"):]
            if "." in name.rsplit("/", 1)[-1] and name != "index.html":
                path = _file(root, name)
                if path is not None:
                    return self._send(request, path, immutable)
        return self.get_response(request)

    def _send(self, request, path, immutable):
        info = path.stat()
        tag = f'"{info.st_mtime_ns:x}-{info.st_size:x}"'
        kind = path.suffix.lower()
        if request.headers.get("If-None-Match") == tag:
            response = HttpResponseNotModified()
        else:
            body = path.read_bytes()
            content_type = TYPES.get(kind) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            response = HttpResponse(content_type=content_type)
            if kind in COMPRESSIBLE and len(body) > 1000 and "gzip" in request.headers.get("Accept-Encoding", ""):
                key = (str(path), tag)
                if key not in _zipped:
                    _zipped[key] = gzip.compress(body, 6)
                body = _zipped[key]
                response["Content-Encoding"] = "gzip"
            response.content = body
            response["Content-Length"] = str(len(body))
        response["ETag"] = tag
        response["Vary"] = "Accept-Encoding"
        # the service worker and the files that decide how the site installs must be checked every time
        if path.name in ("sw.js", "site.webmanifest", "theme.js", "offline.html"):
            response["Cache-Control"] = "no-cache"
        else:
            response["Cache-Control"] = "public, max-age=31536000, immutable" if immutable else "public, max-age=86400"
        if path.name == "sw.js":
            response["Service-Worker-Allowed"] = "/"
        if kind in (".png", ".webp", ".ico"):  # link previews and mail programs show the logo from elsewhere
            response["Cross-Origin-Resource-Policy"] = "cross-origin"
        return response


@require_safe
def spa(request, path=""):
    """Every other address: the app draws it. Unknown addresses answer 404 so search engines drop them."""
    if path.endswith("/") and path.strip("/"):
        bare = "/" + path.rstrip("/")
        try:
            if resolve(bare).func is not spa:  # one address per public page
                query = request.META.get("QUERY_STRING", "")
                return HttpResponsePermanentRedirect(bare + (f"?{query}" if query else ""))
        except Resolver404:
            pass
    try:
        page = (Path(settings.FRONTEND_DIST) / "index.html").read_text(encoding="utf-8")
    except OSError:
        return HttpResponse("The front end has not been built.", status=503, content_type="text/plain")
    page = re.sub(r'<meta\s+name="robots"[^>]*>', "", page)
    page = page.replace("</head>", '<meta name="robots" content="noindex, nofollow"></head>', 1)
    response = HttpResponse(page, status=200 if APP_ROUTES.match(path) else 404,
                            content_type="text/html; charset=utf-8")
    response["Cache-Control"] = "no-cache"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
