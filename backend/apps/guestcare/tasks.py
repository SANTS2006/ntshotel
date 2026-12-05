from celery import shared_task

from .privacy import apply_retention


@shared_task
def apply_guest_retention():
    return apply_retention()
