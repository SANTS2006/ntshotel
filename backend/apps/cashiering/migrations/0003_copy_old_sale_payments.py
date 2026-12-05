"""Carry restaurant and event payments recorded by the previous design into the ledger."""
from django.db import migrations


def forward(apps, schema_editor):
    Sale = apps.get_model("cashiering", "SalePayment")
    for o in apps.get_model("restaurant", "Order").objects.filter(paid_at__isnull=False, total__gt=0):
        row = Sale.objects.create(tenant=o.tenant, branch=o.branch, order=o, amount=o.total, currency=o.tenant.currency,
                                  method=o.paid_method, reference=o.paid_reference, recorded_by=o.paid_by,
                                  number=f"RC-M{o.pk.hex[:14].upper()}")
        Sale.objects.filter(pk=row.pk).update(created_at=o.paid_at)
    for p in apps.get_model("events", "EventPayment").objects.all():
        row = Sale.objects.create(tenant=p.tenant, branch=p.branch, event=p.booking, amount=p.amount,
                                  currency=p.tenant.currency, method=p.method, reference=p.reference,
                                  recorded_by=p.recorded_by, number=f"RC-M{p.pk.hex[:14].upper()}")
        Sale.objects.filter(pk=row.pk).update(created_at=p.created_at)


class Migration(migrations.Migration):
    dependencies = [("cashiering", "0002_salepayment"), ("restaurant", "0001_initial"), ("events", "0002_postgres_venue_exclusion")]
    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
