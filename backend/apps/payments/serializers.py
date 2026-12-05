from decimal import Decimal

from rest_framework import serializers

from .models import BookingRefund


class BookingRefundSerializer(serializers.ModelSerializer):
    class Meta:
        model = BookingRefund
        fields = ["id", "number", "amount", "currency", "method", "reference", "reason", "created_at"]


class RefundInput(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    method = serializers.ChoiceField(choices=["cash", "bank_transfer", "mobile_money", "card"])
    reason = serializers.CharField(max_length=300)
    reference = serializers.CharField(required=False, allow_blank=True, max_length=100, default="")
