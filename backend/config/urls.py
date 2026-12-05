from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path, re_path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from apps.core import web
from apps.tenants import prerender, seo

from . import apidocs  # noqa: F401  (OpenAPI descriptions)

urlpatterns = [
    # public pages with their content already in the HTML; the web server sends only these addresses here
    path("", prerender.platform_home),
    path("privacy", prerender.platform_page, {"key": "privacy"}),
    path("terms", prerender.platform_page, {"key": "terms"}),
    path("hotels/<slug:slug>", prerender.hotel_page),
    path("hotels/<slug:slug>/rooms", prerender.hotel_page, {"section": "rooms"}),
    path("hotels/<slug:slug>/rooms/<uuid:room>", prerender.hotel_page),
    path("hotels/<slug:slug>/about", prerender.hotel_page, {"section": "about"}),
    path("hotels/<slug:slug>/gallery", prerender.hotel_page, {"section": "gallery"}),
    path("hotels/<slug:slug>/faq", prerender.hotel_page, {"section": "faq"}),
    path("hotels/<slug:slug>/contact", prerender.hotel_page, {"section": "contact"}),
    path("hotels/<slug:slug>/policies/<slug:policy>", prerender.hotel_page),
    path("django-admin/", admin.site.urls),
    path("robots.txt", seo.robots),
    path("sitemap.xml", seo.sitemap_index),
    path("sitemaps/platform.xml", seo.platform_sitemap),
    path("sitemaps/hotel-<slug:slug>.xml", seo.hotel_sitemap),
    path("api/v1/auth/", include("apps.accounts.urls")),
    path("api/v1/", include("apps.accounts.public_urls")),
    path("api/v1/", include("apps.accounts.role_urls")),
    path("api/v1/", include("apps.tenants.urls")),
    path("api/v1/", include("apps.rooms.urls")),
    path("api/v1/", include("apps.reservations.urls")),
    path("api/v1/", include("apps.frontdesk.urls")),
    path("api/v1/", include("apps.payments.urls")),
    path("api/v1/", include("apps.operations.urls")),
    path("api/v1/", include("apps.restaurant.urls")),
    path("api/v1/", include("apps.events.urls")),
    path("api/v1/", include("apps.cashiering.urls")),
    path("api/v1/", include("apps.audit_logs.urls")),
    path("api/v1/", include("apps.guestcare.urls")),
    path("api/v1/", include("apps.hr.urls")),
    path("api/v1/", include("apps.payroll.urls")),
    path("api/v1/", include("apps.inventory.urls")),
    path("api/v1/", include("apps.marketing.urls")),
    path("api/v1/", include("apps.reports.urls")),
    path("api/v1/", include("apps.backups.urls")),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema")),
]

if settings.DEBUG:  # local uploads only; production uses Cloudinary or the web server
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# last: the app's own addresses. API, files and the Django admin are left out so that they keep their own 404s.
urlpatterns.append(re_path(r"^(?!api/|ws/|static/|media/|django-admin|sitemaps/)(?P<path>.*)$", web.spa))
