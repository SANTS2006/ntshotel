"""A person's own notification choices, and confirming their phone number before anything is texted to it."""
import secrets

import requests
from django.core.cache import cache
from django.utils.crypto import constant_time_compare, salted_hmac
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.audit_logs.service import log_action
from apps.core.api import valid

from . import brevo, preferences

CODE_SECONDS = 600
MAX_ATTEMPTS = 5
PER_NUMBER_PER_HOUR = 3


class PreferenceInput(serializers.Serializer):
    preferences = serializers.DictField(
        child=serializers.ListField(child=serializers.ChoiceField(choices=preferences.CHANNELS)))


class PhoneCodeInput(serializers.Serializer):
    code = serializers.RegexField(r"^\d{6}$")


def _state(user):
    names = preferences.categories_for(user)
    chosen = user.notification_prefs or {}
    return {
        "categories": [{"key": k, "label": preferences.CATEGORIES[k]} for k in names],
        "channels": [{"key": c, "available": not why, "reason": why} for c in preferences.CHANNELS
                     for why in [preferences.unavailable(user.tenant, c)]],
        "preferences": {k: [c for c in preferences.CHANNELS if c in chosen.get(k, [])] for k in names},
        "phone": preferences.e164(user.phone),
        "phone_confirmed": preferences.phone_confirmed(user),
    }


def _refuse(detail, status=400):
    return Response({"error": {"code": "invalid", "detail": detail}}, status=status)


class PreferencesView(APIView):
    def get(self, request):
        return Response(_state(request.user))

    def put(self, request):
        user = request.user
        wanted = valid(request, PreferenceInput)["preferences"]
        allowed = preferences.categories_for(user)
        if set(wanted) - set(allowed):
            return _refuse("There is no such kind of notification for your account.")
        before = user.notification_prefs or {}
        for category, channels in wanted.items():
            for channel in set(channels) - set(before.get(category, [])):
                why = preferences.unavailable(user.tenant, channel)
                if why:
                    return _refuse(f"{channel}: {why}")
                if channel in preferences.PHONE_CHANNELS and not preferences.phone_confirmed(user):
                    return _refuse("Confirm your phone number first.")
        user.notification_prefs = {**before, **{k: sorted(set(v)) for k, v in wanted.items()}}
        user.save(update_fields=["notification_prefs"])
        return Response(_state(user))


def _digest(user, number, code):
    return salted_hmac("phone-code", f"{user.pk}:{number}:{code}").hexdigest()


class PhoneCodeView(APIView):
    """Texts a six-digit code to the number saved on the account."""
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "phone_code"

    def post(self, request):
        user = request.user
        why = preferences.unavailable(user.tenant, "sms")
        if why:
            return _refuse(f"Text messages: {why}")
        number = preferences.e164(user.phone)
        if not number:
            return _refuse("Save your phone number with its country code first, like +232 76 123456.")
        # a second limit by number, so several accounts cannot be used to flood one phone
        key = f"phone-code-to:{number}"
        cache.add(key, 0, 3600)
        if cache.incr(key) > PER_NUMBER_PER_HOUR:
            return _refuse("Too many codes have been sent to this number. Try again later.", 429)
        code = f"{secrets.randbelow(1_000_000):06d}"
        try:
            brevo.sms(number, f"{user.tenant.name}: your code is {code}. It expires in 10 minutes.")
        except requests.RequestException:
            return _refuse("The code could not be sent. Check the number and try again.", 502)
        cache.set(f"phone-code:{user.pk}", {"number": number, "digest": _digest(user, number, code), "tries": 0},
                  CODE_SECONDS)
        return Response({"detail": "A code has been sent by text message."})


class PhoneVerifyView(APIView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"

    def post(self, request):
        user = request.user
        code = valid(request, PhoneCodeInput)["code"]
        key = f"phone-code:{user.pk}"
        sent = cache.get(key)
        wrong = "That code is wrong or has expired."
        if not sent or sent["number"] != preferences.e164(user.phone) or sent["tries"] >= MAX_ATTEMPTS:
            return _refuse(wrong)
        if not constant_time_compare(sent["digest"], _digest(user, sent["number"], code)):
            cache.set(key, {**sent, "tries": sent["tries"] + 1}, CODE_SECONDS)
            return _refuse(wrong)
        cache.delete(key)
        user.verified_phone = sent["number"]
        user.save(update_fields=["verified_phone"])
        log_action("account.phone_confirmed", request=request, tenant=user.tenant, resource=user)
        return Response(_state(user))
