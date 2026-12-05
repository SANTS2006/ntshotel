from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone

from apps.reservations.models import Reservation

from .models import Package, Promotion

# Bookings in these states no longer use up a promotion.
RELEASED = (Reservation.Status.CANCELLED, Reservation.Status.EXPIRED, Reservation.Status.NO_SHOW,
            Reservation.Status.REFUNDED)


class PromoError(Exception):
    pass


def apply_promotion(*, tenant, code, nights, lines):
    """lines: [(category_id, amount)]. Returns (promotion, discount). Must run inside the booking transaction:
    the promotion row stays locked so the usage limit cannot be overshot."""
    promo = Promotion.objects.select_for_update().filter(tenant=tenant, code=code.strip().upper(), is_active=True).first()
    today = timezone.localdate()
    if promo is None or not promo.valid_from <= today <= promo.valid_to:
        raise PromoError("This promo code is not valid.")
    if nights < promo.min_nights:
        raise PromoError(f"This offer needs a stay of at least {promo.min_nights} nights.")
    subtotal = sum((amount for _, amount in lines), Decimal("0"))
    if subtotal < promo.min_amount:
        raise PromoError("The booking does not reach the minimum amount for this offer.")
    eligible_ids = set(promo.categories.values_list("pk", flat=True))
    eligible = sum((a for category, a in lines if not eligible_ids or category in eligible_ids), Decimal("0"))
    if not eligible:
        raise PromoError("This offer does not apply to the selected rooms.")
    if promo.usage_limit is not None:
        used = Reservation.objects.filter(promotion=promo).exclude(status__in=RELEASED).count()
        if used >= promo.usage_limit:
            raise PromoError("This offer has been fully used.")
    discount = eligible * promo.value / 100 if promo.kind == "percent" else promo.value
    return promo, min(discount, eligible).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def apply_package(*, tenant, package_id, nights, lines):
    """lines = [(category_id, room_amount)]. Returns (package, room_discount, package_price)."""
    package = Package.objects.filter(tenant=tenant, pk=package_id, is_active=True).first()
    if package is None:
        raise PromoError("That package is not available.")
    if nights < package.min_nights:
        raise PromoError(f"This package needs a stay of at least {package.min_nights} nights.")
    allowed = set(package.categories.values_list("pk", flat=True))
    if allowed and any(category not in allowed for category, _ in lines):
        raise PromoError("This package does not apply to the selected rooms.")
    rooms = sum((amount for _, amount in lines), Decimal("0"))
    discount = (rooms * package.room_discount_percent / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return package, discount, package.price
