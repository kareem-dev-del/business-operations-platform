from audit.services import record_event
from django.db import transaction
from rest_framework import serializers

from crm.models import Customer, Product

from .models import SalesOrder, SalesOrderItem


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
    product_name = serializers.CharField(source="product.name", read_only=True)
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
