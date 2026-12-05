"""A person's own profile picture. Every upload is redrawn as a small square JPEG, which also drops camera and
location details that phones put inside photos."""
import logging
import uuid
from io import BytesIO

from django.core.files.base import ContentFile
from rest_framework import serializers
from rest_framework.response import Response

from apps.audit_logs.service import log_action
from apps.core.validators import validate_image_upload

log = logging.getLogger(__name__)
SIZE = 512


def avatar_url(user) -> str | None:
    return user.avatar.url if user is not None and user.avatar else None


class AvatarInput(serializers.Serializer):
    avatar = serializers.FileField(validators=[validate_image_upload])


def squared(upload) -> ContentFile:
    from PIL import Image, ImageOps

    try:
        with Image.open(upload) as source:
            upright = ImageOps.exif_transpose(source).convert("RGBA")
        flat = Image.new("RGB", upright.size, "white")
        flat.paste(upright, mask=upright.getchannel("A"))
        out = BytesIO()
        ImageOps.fit(flat, (SIZE, SIZE)).save(out, "JPEG", quality=85)
    except Exception:
        raise serializers.ValidationError({"avatar": ["Upload a valid image."]})
    return ContentFile(out.getvalue(), name=f"{uuid.uuid4().hex}.jpg")


def discard(user, name: str):
    """The old file is no longer used. A failure to delete it must not undo the change the person asked for."""
    if not name:
        return
    try:
        user.avatar.storage.delete(name)
    except Exception:
        log.warning("Could not delete a replaced profile picture", exc_info=True)


def replace(request, upload=None) -> Response | None:
    """Set (or with no upload, remove) the signed-in person's picture. Returns an error response on failure."""
    user = request.user
    old = user.avatar.name if user.avatar else ""
    if upload is None:
        user.avatar = ""
    else:
        picture = squared(upload)
        try:
            user.avatar.save(picture.name, picture, save=False)
        except Exception:
            log.warning("Could not store a profile picture", exc_info=True)
            return Response({"error": {"code": "storage_unavailable",
                                       "detail": "The picture could not be saved. Try again in a moment."}}, status=503)
    user.save(update_fields=["avatar"])
    discard(user, old)
    log_action("auth.avatar_changed" if upload else "auth.avatar_removed", request=request, resource=user)
    return None
