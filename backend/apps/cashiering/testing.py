"""Test helper: cash can only be handled with an open shift."""
from decimal import Decimal

from apps.tenants.models import Branch

from .models import CashierShift


def open_till(user, branch=None, opening="0"):
    branch = branch or user.branch or Branch.objects.get(tenant=user.tenant, is_main=True)
    return CashierShift.objects.create(tenant=user.tenant, branch=branch, cashier=user, opening_balance=Decimal(opening))
