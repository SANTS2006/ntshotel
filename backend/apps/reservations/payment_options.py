"""How a hotel lets guests pay for an online booking. The hotel chooses which to offer.

A hotel that has not chosen keeps the earlier behaviour: pay online, either in full or the one deposit percentage.
"""
from decimal import Decimal

PAY_AT_HOTEL, DEPOSIT, FULL, NON_REFUNDABLE = "pay_at_hotel", "deposit", "full", "non_refundable"
LABELS = {PAY_AT_HOTEL: "Pay at the hotel", DEPOSIT: "Pay a deposit now", FULL: "Pay in full now",
          NON_REFUNDABLE: "Non-refundable, pay in full now"}
MAX_UNPAID_AT_HOTEL = 2  # unpaid pay-at-hotel bookings one guest may have waiting, so rooms cannot be hoarded


def _percent(tenant, key, default):
    return Decimal(str(tenant.settings.get(key, default)))


def chosen_by_hotel(tenant):
    return [o for o in tenant.settings.get("booking_payment_options") or [] if o in LABELS]


def available(tenant):
    """The options a guest can pick from now, in the order they are offered."""
    chosen = chosen_by_hotel(tenant)
    if not chosen:
        return [DEPOSIT if 0 < _percent(tenant, "deposit_percent", 100) < 100 else FULL]
    online = bool(tenant.settings.get("online_payments_enabled"))
    return [o for o in LABELS if o in chosen and (o == PAY_AT_HOTEL or online)]


def rules(tenant, option):
    """(share of the total to pay now, extra discount) as percentages."""
    deposit = {PAY_AT_HOTEL: Decimal("0"), DEPOSIT: _percent(tenant, "deposit_percent", 100)}.get(option, Decimal("100"))
    discount = _percent(tenant, "non_refundable_discount_percent", 0) if option == NON_REFUNDABLE else Decimal("0")
    return deposit, discount


def sentence(tenant, option):
    deposit, discount = rules(tenant, option)
    if option == PAY_AT_HOTEL:
        return "Nothing is paid now. You pay the hotel when you stay."
    if option == DEPOSIT:
        return f"You pay {deposit.normalize():f}% now to keep the booking and the rest to the hotel."
    if option == NON_REFUNDABLE:
        saving = f" The price is reduced by {discount.normalize():f}%." if discount else ""
        return "You pay in full now and nothing is returned if you cancel or do not arrive." + saving
    return "You pay the full price now to keep the booking."
