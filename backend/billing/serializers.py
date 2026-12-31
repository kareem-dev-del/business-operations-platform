from decimal import Decimal

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .models import (
    Invoice,
    InvoiceItem,
    Payment,
    Refund,
    SupplierBill,
    SupplierBillItem,
    SupplierPayment,
)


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


class RefundReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = Refund
        fields = ["id", "payment", "idempotency_key", "amount", "reason", "reference", "recorded_by", "created_at"]
        read_only_fields = fields


class InvoiceReadSerializer(serializers.ModelSerializer):
    items = InvoiceItemReadSerializer(many=True, read_only=True)
    payments = PaymentReadSerializer(many=True, read_only=True)
    refunds = RefundReadSerializer(many=True, read_only=True)
    paid_amount = serializers.SerializerMethodField()
    refunded_amount = serializers.SerializerMethodField()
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
            "refunded_amount",
            "remaining_amount",
            "items",
            "payments",
            "refunds",
            "issued_at",
            "void_reason",
            "voided_at",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.DecimalField(max_digits=14, decimal_places=2))
    def get_paid_amount(self, invoice):
        paid = sum((payment.amount for payment in invoice.payments.all()), Decimal("0.00"))
        return paid - self.get_refunded_amount(invoice)

    @extend_schema_field(serializers.DecimalField(max_digits=14, decimal_places=2))
    def get_refunded_amount(self, invoice):
        return sum((refund.amount for refund in invoice.refunds.all()), Decimal("0.00"))

    @extend_schema_field(serializers.DecimalField(max_digits=14, decimal_places=2))
    def get_remaining_amount(self, invoice):
        return invoice.total_amount - self.get_paid_amount(invoice)


class PaymentCreateSerializer(serializers.Serializer):
    idempotency_key = serializers.UUIDField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    method = serializers.ChoiceField(choices=Payment.Method.choices)
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True)


class InvoiceVoidSerializer(serializers.Serializer):
    reason = serializers.CharField(allow_blank=False, trim_whitespace=True)


class RefundCreateSerializer(serializers.Serializer):
    idempotency_key = serializers.UUIDField()
    payment_id = serializers.IntegerField(min_value=1)
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    reason = serializers.CharField(allow_blank=False, trim_whitespace=True)
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True)


class SupplierBillCreateSerializer(serializers.Serializer):
    supplier_invoice_number = serializers.CharField(max_length=100, trim_whitespace=True)
    due_date = serializers.DateField(required=False, allow_null=True)


class SupplierBillItemReadSerializer(serializers.ModelSerializer):
    line_total = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)

    class Meta:
        model = SupplierBillItem
        fields = ["id", "purchase_order_item", "product_name", "product_sku", "quantity", "unit_cost", "line_total"]
        read_only_fields = fields


class SupplierPaymentReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = SupplierPayment
        fields = ["id", "idempotency_key", "amount", "method", "reference", "recorded_by", "paid_at"]
        read_only_fields = fields


class SupplierBillReadSerializer(serializers.ModelSerializer):
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    items = SupplierBillItemReadSerializer(many=True, read_only=True)
    payments = SupplierPaymentReadSerializer(many=True, read_only=True)
    paid_amount = serializers.SerializerMethodField()
    remaining_amount = serializers.SerializerMethodField()
    created_by = serializers.CharField(source="created_by.username", read_only=True)

    class Meta:
        model = SupplierBill
        fields = [
            "id", "purchase_order", "supplier", "supplier_name", "supplier_invoice_number",
            "status", "total_amount", "paid_amount", "remaining_amount", "due_date",
            "issued_at", "created_by", "items", "payments",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.DecimalField(max_digits=14, decimal_places=2))
    def get_paid_amount(self, bill):
        return sum((payment.amount for payment in bill.payments.all()), Decimal("0.00"))

    @extend_schema_field(serializers.DecimalField(max_digits=14, decimal_places=2))
    def get_remaining_amount(self, bill):
        return bill.total_amount - self.get_paid_amount(bill)


class SupplierPaymentCreateSerializer(serializers.Serializer):
    idempotency_key = serializers.UUIDField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))
    method = serializers.ChoiceField(choices=Payment.Method.choices)
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True)
