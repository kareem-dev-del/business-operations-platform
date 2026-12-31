from decimal import Decimal

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from crm.models import Product

from .models import (
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseReceipt,
    PurchaseReceiptItem,
    Supplier,
)


class SupplierReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = Supplier
        fields = [
            "id", "name", "contact_name", "email", "phone", "address",
            "is_active", "created_at", "updated_at",
        ]
        read_only_fields = fields


class SupplierWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Supplier
        fields = ["name", "contact_name", "email", "phone", "address", "is_active"]

    def validate_name(self, value):
        value = value.strip()
        organization = self.context["request"].organization
        matches = Supplier.objects.filter(organization=organization, name__iexact=value)
        if self.instance:
            matches = matches.exclude(pk=self.instance.pk)
        if matches.exists():
            raise serializers.ValidationError("A supplier with this name already exists in this company.")
        return value


class PurchaseOrderItemCreateSerializer(serializers.Serializer):
    product_id = serializers.PrimaryKeyRelatedField(
        source="product",
        queryset=Product.objects.none(),
    )
    quantity = serializers.IntegerField(min_value=1)
    unit_cost = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.00"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        organization = getattr(request, "organization", None)
        if organization:
            self.fields["product_id"].queryset = Product.objects.filter(
                organization=organization,
                is_active=True,
            )


class PurchaseOrderCreateSerializer(serializers.Serializer):
    supplier_id = serializers.PrimaryKeyRelatedField(queryset=Supplier.objects.none())
    expected_delivery_date = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True)
    items = PurchaseOrderItemCreateSerializer(many=True, allow_empty=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        organization = getattr(request, "organization", None)
        if organization:
            self.fields["supplier_id"].queryset = Supplier.objects.filter(
                organization=organization,
                is_active=True,
            )
            self.fields["items"].child.fields["product_id"].queryset = Product.objects.filter(
                organization=organization,
                is_active=True,
            )

    def validate_items(self, items):
        product_ids = [item["product"].pk for item in items]
        if len(product_ids) != len(set(product_ids)):
            raise serializers.ValidationError("Each product can appear only once in an order.")
        return items


class PurchaseOrderItemReadSerializer(serializers.ModelSerializer):
    product_id = serializers.IntegerField(read_only=True)
    quantity_remaining = serializers.IntegerField(read_only=True)
    line_total = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)

    class Meta:
        model = PurchaseOrderItem
        fields = [
            "id", "product_id", "product_name", "product_sku", "quantity_ordered",
            "quantity_received", "quantity_remaining", "unit_cost", "line_total",
        ]
        read_only_fields = fields


class PurchaseReceiptItemReadSerializer(serializers.ModelSerializer):
    purchase_order_item_id = serializers.IntegerField(read_only=True)
    product_name = serializers.CharField(source="purchase_order_item.product_name", read_only=True)
    product_sku = serializers.CharField(source="purchase_order_item.product_sku", read_only=True)

    class Meta:
        model = PurchaseReceiptItem
        fields = ["purchase_order_item_id", "product_name", "product_sku", "quantity"]
        read_only_fields = fields


class PurchaseReceiptReadSerializer(serializers.ModelSerializer):
    items = PurchaseReceiptItemReadSerializer(many=True, read_only=True)
    received_by = serializers.CharField(source="received_by.username", read_only=True)

    class Meta:
        model = PurchaseReceipt
        fields = ["id", "idempotency_key", "reference", "received_by", "received_at", "items"]
        read_only_fields = fields


class PurchaseOrderReadSerializer(serializers.ModelSerializer):
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    items = PurchaseOrderItemReadSerializer(many=True, read_only=True)
    receipts = PurchaseReceiptReadSerializer(many=True, read_only=True)
    total_amount = serializers.SerializerMethodField()
    created_by = serializers.CharField(source="created_by.username", read_only=True)
    cancelled_by = serializers.CharField(
        source="cancelled_by.username", read_only=True, allow_null=True
    )

    class Meta:
        model = PurchaseOrder
        fields = [
            "id", "order_number", "supplier", "supplier_name", "status",
            "expected_delivery_date", "notes", "items", "receipts", "total_amount",
            "created_by", "created_at", "updated_at", "cancelled_at",
            "cancellation_reason", "cancelled_by",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.DecimalField(max_digits=14, decimal_places=2))
    def get_total_amount(self, purchase_order):
        return sum(
            (item.line_total for item in purchase_order.items.all()),
            Decimal("0.00"),
        )


class PurchaseReceiptItemCreateSerializer(serializers.Serializer):
    purchase_order_item_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1)


class PurchaseReceiptCreateSerializer(serializers.Serializer):
    idempotency_key = serializers.UUIDField()
    reference = serializers.CharField(max_length=100, required=False, allow_blank=True)
    items = PurchaseReceiptItemCreateSerializer(many=True, allow_empty=False)

    def validate_items(self, items):
        item_ids = [item["purchase_order_item_id"] for item in items]
        if len(item_ids) != len(set(item_ids)):
            raise serializers.ValidationError("Each purchase order item can appear only once per receipt.")
        return items


class PurchaseOrderCancelSerializer(serializers.Serializer):
    reason = serializers.CharField(allow_blank=False, trim_whitespace=True)
