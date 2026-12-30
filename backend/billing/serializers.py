from decimal import Decimal

from rest_framework import serializers

from .models import Invoice, InvoiceItem, Payment


class InvoiceItemReadSerializer(serializers.ModelSerializer):
    line_total = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)

    class Meta:
        model = InvoiceItem
        fields = [
            "id",
            "product_name",
            "product_sku",
            "quantity",
            "unit_price",
            "line_total",
        ]
        read_only_fields = fields


class PaymentReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payment
        fields = [
            "id",
            "idempotency_key",
            "amount",
            "method",
            "reference",
            "recorded_by",
            "received_at",
        ]
        read_only_fields = fields


class InvoiceReadSerializer(serializers.ModelSerializer):
    items = InvoiceItemReadSerializer(many=True, read_only=True)
    payments = PaymentReadSerializer(many=True, read_only=True)
    paid_amount = serializers.SerializerMethodField()
    remaining_amount = serializers.SerializerMethodField()

    class Meta:
        model = Invoice
        fields = [
            "id",
            "order_id",
            "invoice_number",
            "status",
            "total_amount",
            "paid_amount",
            "remaining_amount",
            "items",
            "payments",
            "issued_at",
        ]
        read_only_fields = fields

    def get_paid_amount(self, invoice):
        return sum((payment.amount for payment in invoice.payments.all()), Decimal("0.00"))

    def get_remaining_amount(self, invoice):
        return invoice.total_amount - self.get_paid_amount(invoice)


class PaymentCreateSerializer(serializers.Serializer):
    idempotency_key = serializers.UUIDField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    method = serializers.ChoiceField(choices=Payment.Method.choices)
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True)
