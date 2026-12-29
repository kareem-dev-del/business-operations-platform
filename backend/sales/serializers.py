from audit.services import record_event
from django.db import transaction
from rest_framework import serializers

from crm.models import Customer, Product

from .models import Quotation, QuotationItem, SalesOrder, SalesOrderItem


class SalesOrderItemInputSerializer(serializers.Serializer):
    product_id = serializers.PrimaryKeyRelatedField(
        queryset=Product.objects.none()
    )
    quantity = serializers.IntegerField(min_value=1)


class SalesOrderCreateSerializer(serializers.Serializer):
    customer_id = serializers.PrimaryKeyRelatedField(queryset=Customer.objects.none())
    items = SalesOrderItemInputSerializer(many=True, allow_empty=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        organization = getattr(request, "organization", None)
        if organization:
            self.fields["customer_id"].queryset = Customer.objects.filter(
                organization=organization
            )
            self.fields["items"].child.fields["product_id"].queryset = Product.objects.filter(
                organization=organization,
                is_active=True,
            )

    @transaction.atomic
    def create(self, validated_data):
        request = self.context["request"]
        order = SalesOrder.objects.create(
            organization=request.organization,
            customer=validated_data["customer_id"],
        )
        for item_data in validated_data["items"]:
            product = item_data["product_id"]
            SalesOrderItem.objects.create(
                order=order,
                product=product,
                product_name=product.name,
                product_sku=product.sku,
                quantity=item_data["quantity"],
                unit_price=product.price,
            )
        record_event(
            action="sales_order.created",
            entity_type="sales_order",
            entity_id=order.pk,
            summary=f"Sales order {order.pk} was created.",
            actor=self.context["request"].user,
            organization=request.organization,
            metadata={"customer_id": order.customer_id, "items_count": len(validated_data["items"])},
        )
        return order


class SalesOrderItemReadSerializer(serializers.ModelSerializer):
    line_total = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        read_only=True,
    )

    class Meta:
        model = SalesOrderItem
        fields = [
            "id",
            "product_id",
            "product_name",
            "product_sku",
            "quantity",
            "unit_price",
            "line_total",
        ]
        read_only_fields = fields


class SalesOrderReadSerializer(serializers.ModelSerializer):
    items = SalesOrderItemReadSerializer(many=True, read_only=True)

    class Meta:
        model = SalesOrder
        fields = ["id", "customer_id", "status", "items", "created_at", "updated_at"]
        read_only_fields = fields


class QuotationItemInputSerializer(serializers.Serializer):
    product_id = serializers.PrimaryKeyRelatedField(queryset=Product.objects.none())
    quantity = serializers.IntegerField(min_value=1)


class QuotationCreateSerializer(serializers.Serializer):
    customer_id = serializers.PrimaryKeyRelatedField(queryset=Customer.objects.none())
    valid_until = serializers.DateField(required=False, allow_null=True)
    items = QuotationItemInputSerializer(many=True, allow_empty=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        organization = getattr(request, "organization", None)
        if organization:
            self.fields["customer_id"].queryset = Customer.objects.filter(
                organization=organization
            )
            self.fields["items"].child.fields["product_id"].queryset = Product.objects.filter(
                organization=organization,
                is_active=True,
            )

    def validate_items(self, items):
        product_ids = [item["product_id"].pk for item in items]
        if len(product_ids) != len(set(product_ids)):
            raise serializers.ValidationError("Each product can appear only once in a quotation.")
        return items

    @transaction.atomic
    def create(self, validated_data):
        request = self.context["request"]
        quotation = Quotation.objects.create(
            organization=request.organization,
            customer=validated_data["customer_id"],
            valid_until=validated_data.get("valid_until"),
            created_by=request.user,
        )
        items_data = validated_data["items"]
        for item_data in items_data:
            product = item_data["product_id"]
            QuotationItem.objects.create(
                quotation=quotation,
                product=product,
                product_name=product.name,
                product_sku=product.sku,
                quantity=item_data["quantity"],
                unit_price=product.price,
            )
        record_event(
            organization=request.organization,
            action="quotation.created",
            entity_type="quotation",
            entity_id=quotation.pk,
            summary=f"Quotation {quotation.pk} was created as a draft.",
            actor=request.user,
            metadata={"customer_id": quotation.customer_id, "items_count": len(items_data)},
        )
        return quotation


class QuotationUpdateSerializer(serializers.Serializer):
    customer_id = serializers.PrimaryKeyRelatedField(
        queryset=Customer.objects.none(),
        required=False,
    )
    valid_until = serializers.DateField(required=False, allow_null=True)
    items = QuotationItemInputSerializer(many=True, allow_empty=False, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        organization = getattr(request, "organization", None)
        if organization:
            self.fields["customer_id"].queryset = Customer.objects.filter(
                organization=organization
            )
            self.fields["items"].child.fields["product_id"].queryset = Product.objects.filter(
                organization=organization,
                is_active=True,
            )

    def validate_items(self, items):
        product_ids = [item["product_id"].pk for item in items]
        if len(product_ids) != len(set(product_ids)):
            raise serializers.ValidationError("Each product can appear only once in a quotation.")
        return items

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Provide at least one field to update.")
        return attrs


class QuotationItemReadSerializer(serializers.ModelSerializer):
    line_total = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)

    class Meta:
        model = QuotationItem
        fields = [
            "id",
            "product_id",
            "product_name",
            "product_sku",
            "quantity",
            "unit_price",
            "line_total",
        ]
        read_only_fields = fields


class QuotationReadSerializer(serializers.ModelSerializer):
    items = QuotationItemReadSerializer(many=True, read_only=True)
    total_amount = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    customer_name = serializers.CharField(source="customer.full_name", read_only=True)
    created_by_id = serializers.IntegerField(read_only=True, allow_null=True)
    converted_order_id = serializers.IntegerField(read_only=True, allow_null=True)

    class Meta:
        model = Quotation
        fields = [
            "id",
            "customer_id",
            "customer_name",
            "status",
            "valid_until",
            "items",
            "total_amount",
            "created_by_id",
            "converted_order_id",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields
