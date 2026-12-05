import logging
from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from apps.reservations.services import expire_stale_holds

from . import monime, payouts, withdrawals
from .models import Payment, RefundPayout, Withdrawal
from .services import sync_monime_payment

logger = logging.getLogger(__name__)


@shared_task
def reconcile_pending_payments():
    """Catch payments whose webhook never arrived."""
    since = timezone.now() - timedelta(days=2)
    for p in Payment.objects.filter(provider="monime", status="pending", created_at__gte=since).exclude(provider_session_id=""):
        try:
            sync_monime_payment(p)
        except monime.MonimeError as exc:
            logger.warning("Reconciliation failed for %s: %s", p.reference, exc)

    # Refunds Monime has accepted but not finished. Ones with an unknown outcome wait for a person.
    for payout in RefundPayout.objects.filter(status="processing").exclude(provider_payout_id="").select_related("tenant"):
        try:
            payouts.sync(payout)
        except monime.MonimeError as exc:
            logger.warning("Payout check failed for %s: %s", payout.pk, exc)

    for withdrawal in Withdrawal.objects.filter(status="processing").exclude(provider_payout_id="") \
            .select_related("tenant", "requested_by"):
        try:
            withdrawals.sync(withdrawal)
        except monime.MonimeError as exc:
            logger.warning("Withdrawal check failed for %s: %s", withdrawal.number, exc)


@shared_task
def expire_holds():
    return expire_stale_holds()
