"""robots.txt and sitemaps. Each hotel has its own sitemap. Private pages are kept out of search results."""
from xml.sax.saxutils import escape

from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_safe

from apps.rooms.models import Room

from .models import PlatformPage, Tenant

PRIVATE = ["/app$", "/app/", "/account", "/login", "/activate", "/forgot-password", "/reset-password", "/q/",
           "/hotels/*/my-bookings", "/hotels/*/payment/", "/hotels/*/dashboard"]
HOTEL_PAGES = ["", "/rooms", "/about", "/gallery", "/faq", "/contact"]
NS = 'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"'


def _base():
    return settings.FRONTEND_URL.rstrip("/")


def _xml(root, tag, urls):
    body = "".join(f"<{tag}><loc>{escape(u)}</loc></{tag}>" for u in urls)
    return HttpResponse(f'<?xml version="1.0" encoding="UTF-8"?><{root} {NS}>{body}</{root}>',
                        content_type="application/xml")


@require_safe
@cache_control(max_age=3600, public=True)
def robots(request):
    lines = ["User-agent: *", *[f"Disallow: {p}" for p in PRIVATE], "Allow: /", f"Sitemap: {_base()}/sitemap.xml"]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain")


@require_safe
@cache_control(max_age=3600, public=True)
def sitemap_index(request):
    slugs = Tenant.objects.filter(status=Tenant.Status.ACTIVE).order_by("slug").values_list("slug", flat=True)
    return _xml("sitemapindex", "sitemap",
                [f"{_base()}/sitemaps/platform.xml", *[f"{_base()}/sitemaps/hotel-{s}.xml" for s in slugs]])


@require_safe
@cache_control(max_age=3600, public=True)
def platform_sitemap(request):
    written = PlatformPage.objects.exclude(body="").order_by("key").values_list("key", flat=True)
    return _xml("urlset", "url", [f"{_base()}/", *[f"{_base()}/{key}" for key in written]])


@require_safe
@cache_control(max_age=3600, public=True)
def hotel_sitemap(request, slug):
    tenant = get_object_or_404(Tenant, slug=slug, status=Tenant.Status.ACTIVE)
    home = f"{_base()}/hotels/{tenant.slug}"
    rooms = Room.objects.filter(tenant=tenant, is_active=True, category__is_active=True, branch__is_active=True)
    return _xml("urlset", "url", [f"{home}{p}" for p in HOTEL_PAGES]
                + [f"{home}/rooms/{pk}" for pk in rooms.order_by("number").values_list("pk", flat=True)])
