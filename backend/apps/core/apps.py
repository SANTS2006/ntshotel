from django.apps import AppConfig


class Config(AppConfig):
    name = "apps.core"

    def ready(self):
        # DRF reads a boolean that is absent from form/multipart data as False (an HTML checkbox convention).
        # This API's clients are not HTML forms: absent must mean "not sent", so model/serializer defaults apply
        # and required decisions (approve, passed) are rejected instead of silently becoming "no".
        from rest_framework import serializers
        from rest_framework.fields import empty

        serializers.BooleanField.default_empty_html = empty

        from .phone import install
        install()

        from .storage_limit import install as watch_storage
        watch_storage()
