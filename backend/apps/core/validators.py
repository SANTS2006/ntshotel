from django.core.exceptions import ValidationError

MAX_IMAGE_BYTES = 5 * 1024 * 1024
ALLOWED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}


def validate_image_upload(f):
    """Size cap + real content check via Pillow (not just the extension / client content-type)."""
    from PIL import Image
    if f.size > MAX_IMAGE_BYTES:
        raise ValidationError("Image must be 5 MB or smaller.")
    try:
        img = Image.open(f)
        fmt = img.format
        img.verify()
    except Exception:
        raise ValidationError("Upload a valid image.")
    finally:
        f.seek(0)
    if fmt not in ALLOWED_IMAGE_FORMATS:
        raise ValidationError("Only JPEG, PNG or WebP images are allowed.")
