"""Cloudinary-backed Django storage for image uploads (logos, avatars, room photos).
Credentials come from CLOUDINARY_CLOUD_NAME / CLOUDINARY_API_KEY / CLOUDINARY_API_SECRET."""
import os

import cloudinary
import cloudinary.uploader
from django.conf import settings
from django.core.files.storage import Storage
from django.utils.deconstruct import deconstructible


@deconstructible
class CloudinaryImageStorage(Storage):
    def __init__(self):
        cloudinary.config(cloud_name=settings.CLOUDINARY_CLOUD_NAME, api_key=settings.CLOUDINARY_API_KEY,
                          api_secret=settings.CLOUDINARY_API_SECRET, secure=True)

    def _save(self, name, content):
        folder, filename = os.path.split(name.replace("\\", "/"))
        content.seek(0)
        result = cloudinary.uploader.upload(
            content, folder=folder or None, public_id=os.path.splitext(filename)[0], resource_type="image",
            unique_filename=True, overwrite=False)
        return f"{result['public_id']}.{result['format']}"

    def url(self, name):
        return f"https://res.cloudinary.com/{settings.CLOUDINARY_CLOUD_NAME}/image/upload/{name}"

    def exists(self, name):
        return False  # unique_filename=True guarantees no collisions

    def delete(self, name):
        cloudinary.uploader.destroy(os.path.splitext(name)[0], resource_type="image")

    def open(self, name, mode="rb"):
        raise NotImplementedError("Files are served directly from Cloudinary's CDN.")

    def size(self, name):
        return 0
