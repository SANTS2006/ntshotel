"""Nightly rates. The only place a room price is calculated."""
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q
from django.utils import timezone

from apps.rooms.models import Bed, Room

from .models import RateRule


def _q(x):
    return Decimal(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def rules_for(tenant, check_in, check_out):
    return list(RateRule.objects.filter(
        Q(start_date__isnull=True) | Q(start_date__lt=check_out), Q(end_date__isnull=True) | Q(end_date__gte=check_in),
        tenant=tenant, is_active=True))


def occupancy_percent(category_id, branch_id, day, cache=None):
    """How full a room category is at a branch on one night, from live allocations (lapsed holds ignored)."""
    from apps.reservations.models import ReservationRoom
    from apps.reservations.services import HOLD_STATUSES, UNSELLABLE_ROOM_STATUSES

    key = (category_id, branch_id, day)
    if cache is not None and key in cache:
        return cache[key]
    rooms = Room.objects.filter(category_id=category_id, branch_id=branch_id, is_active=True) \
        .exclude(status__in=UNSELLABLE_ROOM_STATUSES).select_related("category")
    shared = rooms.filter(category__is_shared=True)
    units = rooms.exclude(category__is_shared=True).count() + Bed.objects.filter(room__in=shared, is_active=True).count()
    taken = ReservationRoom.objects.filter(
        room__category_id=category_id, room__branch_id=branch_id, is_active=True, check_in__lte=day, check_out__gt=day) \
        .exclude(reservation__status__in=HOLD_STATUSES, reservation__hold_expires_at__lte=timezone.now()).count()
    value = Decimal(taken * 100) / units if units else Decimal("0")
    if cache is not None:
        cache[key] = value
    return value


def _matches(rule, category_id, day, stay_nights):
    return ((rule.category_id is None or rule.category_id == category_id)
            and (rule.start_date is None or day >= rule.start_date)
            and (rule.end_date is None or day <= rule.end_date)
            and (not rule.weekdays or day.weekday() in rule.weekdays)
            and stay_nights >= rule.min_nights)


def night_rate(base, category_id, day, rules, *, stay_nights=1, occupancy=None):
    """`occupancy` is a function returning the percentage full on `day`; only asked for when a rule needs it."""
    matching = [r for r in rules if _matches(r, category_id, day, stay_nights)
                and (r.min_occupancy_percent is None
                     or (occupancy is not None and occupancy() >= r.min_occupancy_percent))]
    if not matching:
        return _q(base)
    # highest priority; then a category-specific rule; then the newest
    rule = max(matching, key=lambda r: (r.priority, r.category_id is not None, r.created_at))
    if rule.adjustment == "price":
        price = rule.value
    elif rule.adjustment == "percent":
        price = base * (Decimal("100") + rule.value) / 100
    else:
        price = base + rule.value
    return _q(max(price, Decimal("0")))


def base_price(room, bed=None):
    return bed.price_per_night if bed and bed.price_per_night is not None else room.effective_price


def nightly(room, bed, check_in, check_out, rules=None, *, stay_nights=None, corporate=None, cache=None):
    """{iso date: Decimal} for every night in [check_in, check_out).
    `stay_nights` is the length of the whole stay when pricing only part of it (extensions, overstays)."""
    if rules is None:
        rules = rules_for(room.tenant, check_in, check_out)
    base = base_price(room, bed)
    cache = {} if cache is None else cache
    stay_nights = stay_nights or (check_out - check_in).days
    rates = {}
    for n in range((check_out - check_in).days):
        day = check_in + timedelta(days=n)
        rate = night_rate(base, room.category_id, day, rules, stay_nights=stay_nights,
                          occupancy=lambda: occupancy_percent(room.category_id, room.branch_id, day, cache))
        if corporate is not None:
            rate = _q(rate * (Decimal("100") - corporate.discount_percent) / 100)
        rates[day.isoformat()] = rate
    return rates
