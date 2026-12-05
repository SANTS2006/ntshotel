"""What a guest sees before confirming: the price, line by line, and the terms they are agreeing to."""
import hashlib
import json

from . import payment_options
from .services import cancellation_policy

TEXTS = (("booking_policy", "Booking policy"), ("terms", "Terms and conditions"),
         ("checkin_policy", "Check-in and check-out policy"), ("guest_rules", "Guest rules"))


def cancellation_sentence(tenant, option=""):
    if option == payment_options.NON_REFUNDABLE:
        return ("This booking cannot be refunded: cancelling or not arriving costs the full price, "
                "and it cannot be changed online.")
    rules = cancellation_policy(tenant)
    if not rules["fee_percent"] and not rules["no_show_fee_percent"]:
        return "There is no cancellation fee."
    parts = []
    if rules["fee_percent"]:
        when = (f"less than {rules['free_days']} day(s) before arrival" if rules["free_days"]
                else "on or after the arrival date")
        parts.append(f"Cancelling {when} costs {rules['fee_percent']}% of the booking.")
        if not rules["free_days"]:
            parts = ["Cancelling before the arrival date is free."]
    if rules["no_show_fee_percent"]:
        parts.append(f"Not arriving costs {rules['no_show_fee_percent']}% of the booking.")
    return " ".join(parts)


def booking_terms(tenant, option=""):
    """The terms as they stand, with a fingerprint so a booking can show exactly which were accepted."""
    written = tenant.settings.get("website", {})
    sections = [{"title": "Cancellation", "text": cancellation_sentence(tenant, option)}]
    if option and payment_options.chosen_by_hotel(tenant):
        sections.insert(0, {"title": "Payment", "text": payment_options.sentence(tenant, option)})
    sections += [{"title": title, "text": written[key]} for key, title in TEXTS if written.get(key)]
    version = hashlib.sha256(json.dumps(sections, sort_keys=True).encode()).hexdigest()[:32]
    return {"version": version, "sections": sections}
