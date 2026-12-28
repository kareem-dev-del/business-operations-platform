from rest_framework import serializers

from crm.models import Product
from .models import StockBalance, StockMovement


class StockReceiptSerializer(serializers.Serializer):
    product_id = serializers.PrimaryKeyRelatedField(
        source="product",
        queryset=Product.objects.none(),
    )
    quantity = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(max_length=255)
    reference = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        organization = getattr(request, "organization", None)
        if organization:
            self.fields["product_id"].queryset = Product.objects.filter(
                organization=organization,
                is_active=True,
            )


class StockReceiptResponseSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    quantity_on_hand = serializers.IntegerField()
    quantity_reserved = serializers.IntegerField()
    quantity_available = serializers.IntegerField()
    movement_id = serializers.IntegerField()


class StockBalanceSerializer(serializers.ModelSerializer):
    product_id = serializers.IntegerField(read_only=True)
    quantity_available = serializers.IntegerField(read_only=True)

    class Meta:
        model = StockBalance
        fields = [
            "product_id",
            "quantity_on_hand",
            "quantity_reserved",
            "quantity_available",
            "updated_at",
        ]


class StockMovementSerializer(serializers.ModelSerializer):
    product_id = serializers.IntegerField(read_only=True)
    created_by = serializers.CharField(
        source="created_by.username",
        read_only=True,
        allow_null=True,
    )

    class Meta:
        model = StockMovement
        fields = [
            "id",
            "product_id",
            "movement_type",
            "quantity_change",
            "reason",
            "reference",
            "created_by",
            "created_at",
        ]
        read_only_fields = fields
