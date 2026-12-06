"""A hotel's own web app manifest and home-screen icon, so installing from a hotel's site shows that hotel, not the platform."""
import io

from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from PIL import Image, ImageDraw, ImageFont
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from .models import Tenant


def initials(name):
    words = [w for w in name.replace("-", " ").split() if w[:1].isalnum()]
    return ("".join(w[0] for w in words[:2]) or name[:1] or "H").upper()


def _active(slug):
    return get_object_or_404(Tenant, slug=slug, status=Tenant.Status.ACTIVE)


@extend_schema(responses={200: None})
class HotelManifestView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, slug):
        t = _active(slug)
        icon = f"/api/v1/public/hotels/{t.slug}/icon.png"
        data = {
            "id": f"/hotels/{t.slug}", "name": t.name, "short_name": t.name[:12], "description": t.description[:150] or t.name,
            "start_url": f"/hotels/{t.slug}/dashboard", "scope": "/", "display": "standalone",
            "theme_color": t.primary_color, "background_color": "#ffffff",
            "icons": [
                {"src": f"{icon}?size=192", "sizes": "192x192", "type": "image/png", "purpose": "any"},
                {"src": f"{icon}?size=512", "sizes": "512x512", "type": "image/png", "purpose": "any"},
                {"src": f"{icon}?size=512&pad=1", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
            ],
        }
        return JsonResponse(data, content_type="application/manifest+json", headers={"Cache-Control": "no-cache"})


@extend_schema(responses={200: bytes})
class HotelIconView(APIView):
    """The uploaded logo on the hotel's colour, or its initials when there is no logo."""
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request, slug):
        t = _active(slug)
        try:
            size = min(max(int(request.GET.get("size", 192)), 48), 512)
        except ValueError:
            raise Http404 from None
        pad = request.GET.get("pad") == "1"
        img = Image.new("RGB", (size, size), t.primary_color)
        inner = int(size * (0.6 if pad else 0.8))
        drawn = False
        if t.logo:
            try:
                with t.logo.open("rb") as f:
                    logo = Image.open(f).convert("RGBA")
                logo.thumbnail((inner, inner))
                img.paste(logo, ((size - logo.width) // 2, (size - logo.height) // 2), logo)
                drawn = True
            except Exception:  # noqa: BLE001  a missing or unreadable file falls back to initials
                drawn = False
        if not drawn:
            text = initials(t.name)
            font = ImageFont.load_default(size=int(inner * (0.62 if len(text) > 1 else 0.8)))
            d = ImageDraw.Draw(img)
            left, top, right, bottom = d.textbbox((0, 0), text, font=font)
            d.text(((size - (right - left)) / 2 - left, (size - (bottom - top)) / 2 - top), text, font=font, fill="#ffffff")
        out = io.BytesIO()
        img.save(out, "PNG", optimize=True)
        return HttpResponse(out.getvalue(), content_type="image/png", headers={"Cache-Control": "public, max-age=3600"})
