"""Public pages with their words already in the HTML, for search engines and link previews that run no scripts.

The web server sends only the public addresses here. The built front end (index.html) is read, given this page's
title, description, social tags and structured data, and a plain version of its content inside the root element,
which the app replaces as soon as it starts. The same page is served to everybody.
"""
import json
import re
from html import escape
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse
from django.views.decorators.http import require_safe

from .models import HotelPhoto, PlatformPage, Tenant
from .website import _rooms, content_of
from apps.reservations.services import cancellation_policy

ROOT = '<div id="root"></div>'
POLICIES = {"privacy": ("privacy_policy", "Privacy Policy"), "terms": ("terms", "Terms and Conditions"),
            "booking": ("booking_policy", "Booking Policy"),
            "cancellation": (None, "Cancellation and Refund Policy"),
            "check-in": ("checkin_policy", "Check-in and Check-out Policy"),
            "rules": ("guest_rules", "Guest Rules and Regulations")}
HOTEL_NAV = [("", "Home"), ("/rooms", "Rooms"), ("/about", "About"), ("/gallery", "Gallery"), ("/faq", "Questions"),
             ("/contact", "Contact")]
UNWRITTEN = "This page has not been published yet."


def _base():
    return settings.FRONTEND_URL.rstrip("/")


def _absolute(url):
    return url if not url or url.startswith(("http://", "https://")) else _base() + "/" + url.lstrip("/")


def _p(text):
    return "".join(f"<p>{escape(line.strip())}</p>" for line in str(text or "").splitlines() if line.strip())


def _list(items):
    return "<ul>" + "".join(f"<li>{item}</li>" for item in items) + "</ul>" if items else ""


def _link(path, text):
    return f'<a href="{escape(path)}">{escape(text)}</a>'


def render(path, *, title, body, description="", image="", data=None, status=200):
    index = Path(settings.FRONTEND_DIST) / "index.html"
    try:
        page = index.read_text(encoding="utf-8")
    except OSError:
        return HttpResponse("The front end has not been built.", status=503, content_type="text/plain")
    url, picture = _base() + path, _absolute(image or "/og-image.png")
    summary = " ".join(str(description or "").split())[:160]
    tags = [("name", "description", summary), ("property", "og:title", title),
            ("property", "og:description", summary), ("property", "og:type", "website"), ("property", "og:url", url),
            ("property", "og:image", picture),
            ("name", "twitter:card", "summary_large_image" if picture else "summary"),
            ("name", "twitter:title", title), ("name", "twitter:description", summary),
            ("name", "twitter:image", picture),
            ("name", "robots", "index, follow" if status == 200 else "noindex")]
    if path == "/" and settings.GOOGLE_SITE_VERIFICATION:
        tags.append(("name", "google-site-verification", settings.GOOGLE_SITE_VERIFICATION))
    head = "".join(f'<meta {kind}="{name}" content="{escape(value)}">' for kind, name, value in tags)
    head += f'<link rel="canonical" href="{escape(url)}">'
    if data:
        # "<" is written as an escape so that nothing a hotel types can close the script element
        text = json.dumps({"@context": "https://schema.org", **{k: v for k, v in data.items() if v}})
        head += '<script type="application/ld+json">' + text.replace("<", "\\u003c") + "</script>"
    page = re.sub(r'<meta\s+name="description"[^>]*>', "", page)
    page = re.sub(r"<title>.*?</title>", lambda _: f"<title>{escape(title)}</title>", page, count=1, flags=re.S)
    page = page.replace("</head>", head + "</head>", 1).replace(ROOT, f'<div id="root">{body}</div>', 1)
    response = HttpResponse(page, status=status, content_type="text/html; charset=utf-8")
    response["Cache-Control"] = "public, max-age=300"
    return response


def _missing(path):
    return render(path, title="Page not found", body="<h1>Page not found</h1>", status=404)


@require_safe
def platform_home(request):
    name = settings.PLATFORM_NAME
    text = ("Reservations, front desk, payments, restaurant, housekeeping, staff and a booking website for each "
            "hotel and hostel.")
    contact = [escape(f"{label}: {value}") for label, value in
               (("Email", settings.PLATFORM_CONTACT_EMAIL), ("Phone", settings.PLATFORM_CONTACT_PHONE),
                ("WhatsApp", settings.PLATFORM_WHATSAPP)) if value]
    body = (f"<h1>Run your hotel or hostel from one system</h1>{_p(text)}{_p(settings.PLATFORM_PRICING_TEXT)}"
            f"{_list(contact)}<p>{_link('/privacy', 'Privacy policy')} {_link('/terms', 'Terms of service')}</p>")
    return render("/", title=f"{name}: hotel and hostel management software", description=text, body=body,
                  data={"@graph": [
                      {"@type": "Organization", "@id": f"{_base()}/#organization", "name": name, "url": f"{_base()}/",
                       "logo": f"{_base()}/logo.png"},
                      {"@type": "WebSite", "name": name, "url": f"{_base()}/",
                       "publisher": {"@id": f"{_base()}/#organization"}},
                      {"@type": "SoftwareApplication", "name": name, "applicationCategory": "BusinessApplication",
                       "operatingSystem": "Web", "description": text, "image": f"{_base()}/og-image.png"},
                  ]})


@require_safe
def platform_page(request, key):
    title = {"privacy": "Privacy policy", "terms": "Terms of service"}[key]
    saved = PlatformPage.objects.filter(key=key).first()
    text = saved.body if saved else ""
    return render(f"/{key}", title=f"{title} · {settings.PLATFORM_NAME}", description=text,
                  body=f"<h1>{title}</h1>{_p(text or UNWRITTEN)}")


@require_safe
def hotel_page(request, slug, section="", room=None, policy=None):
    path = request.path.rstrip("/")
    hotel = Tenant.objects.filter(slug=slug, status=Tenant.Status.ACTIVE).first()
    if hotel is None:
        return _missing(path)
    home = f"/hotels/{hotel.slug}"
    words = content_of(hotel)
    logo = hotel.logo.url if hotel.logo else ""
    description = hotel.description or ", ".join(x for x in (hotel.name, hotel.city) if x)
    image, title, body = logo, "", ""

    def room_link(r):
        return _link(f"{home}/rooms/{r.pk}", f"{r.category.name}, room {r.number}") + escape(
            f": {hotel.currency} {r.effective_price} per night")

    if room is not None:
        found = _rooms(hotel).filter(pk=room).first()
        if found is None:
            return _missing(path)
        title = f"{found.category.name}, room {found.number}"
        description = found.description or found.category.description or description
        first = found.images.first()
        image = first.image.url if first else logo
        body = (_p(description) + _p(f"{hotel.currency} {found.effective_price} per night")
                + _list([escape(a.name) for a in found.amenities.all()]))
    elif section == "rooms":
        title, body = "Rooms", _list([room_link(r) for r in _rooms(hotel)])
    elif section == "about":
        title = "About"
        body = "".join(f"<h2>{heading}</h2>{_p(words[key])}" for key, heading in
                       (("history", "History"), ("mission", "Mission"), ("vision", "Vision"),
                        ("management", "Management"), ("facilities", "Facilities")) if words[key])
    elif section == "gallery":
        title = "Gallery"
        photos = HotelPhoto.objects.filter(tenant=hotel).order_by("sort_order", "created_at")[:60]
        body = "".join(f'<img src="{escape(p.image.url)}" alt="{escape(p.caption or hotel.name)}">' for p in photos)
    elif section == "faq":
        title, body = "Questions", _p(words["faqs"])
    elif section == "contact":
        title = "Contact"
        body = _list([escape(x) for x in (hotel.address, hotel.city, hotel.country, hotel.contact_phone,
                                          hotel.contact_email) if x]) + _p(words["directions"])
    elif policy is not None:
        if policy not in POLICIES:
            return _missing(path)
        key, title = POLICIES[policy]
        if key:
            body = _p(words[key] or UNWRITTEN)
        else:
            rules = cancellation_policy(hotel)
            body = _p(f"Free cancellation up to {rules['free_days']} day(s) before arrival. After that the fee is "
                      f"{rules['fee_percent']}% of the booking; not turning up costs {rules['no_show_fee_percent']}%.")
    else:
        body = (_p(hotel.description) + "".join(_p(words[k]) for k in ("highlights", "facilities"))
                + _list([room_link(r) for r in _rooms(hotel)[:12]]))

    heading = f"{title} · {hotel.name}" if title else hotel.name
    nav = " ".join(_link(home + suffix, text) for suffix, text in HOTEL_NAV)
    return render(
        path, title=heading, description=description, image=image,
        body=f"<nav>{nav}</nav><h1>{escape(heading)}</h1>{body}",
        data={"@type": "Hotel", "name": hotel.name, "description": hotel.description,
              "telephone": hotel.contact_phone, "email": hotel.contact_email, "url": _base() + home,
              "address": {"@type": "PostalAddress", "streetAddress": hotel.address,
                          "addressLocality": hotel.city, "addressCountry": str(hotel.country or "")}})
