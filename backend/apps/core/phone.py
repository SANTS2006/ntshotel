"""One shape for every phone number the server stores: international form, +23276123456."""
import re

from rest_framework import serializers

PHONE_FIELDS = {"phone", "contact_phone", "whatsapp_number", "admin_phone", "client_phone"}


def normalise(value):
    """+232 76 123-456 or 00232 76 123456 -> +23276123456. Blank stays blank. Raises ValueError for anything else."""
    text = (value or "").strip()
    if not text:
        return ""
    cleaned = re.sub(r"[\s().\-]", "", text)
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    if not re.fullmatch(r"\+[1-9]\d{6,14}", cleaned):
        raise ValueError("Enter the number with its country code, like +23276123456.")
    return cleaned


class PhoneField(serializers.CharField):
    def to_internal_value(self, data):
        try:
            return normalise(super().to_internal_value(data))
        except ValueError as exc:
            raise serializers.ValidationError(str(exc))


def install():
    """Every serializer field called phone (and its cousins) normalises on the way in, without each serializer asking."""
    original = serializers.ModelSerializer.build_standard_field

    def build_standard_field(self, field_name, model_field):
        klass, kwargs = original(self, field_name, model_field)
        if field_name in PHONE_FIELDS and issubclass(klass, serializers.CharField):
            klass = PhoneField
        return klass, kwargs

    serializers.ModelSerializer.build_standard_field = build_standard_field
