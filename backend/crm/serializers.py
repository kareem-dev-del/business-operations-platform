from django.contrib.auth import get_user_model
from rest_framework import serializers

from .models import Customer, Lead, LeadActivity, Product

User = get_user_model()


class CustomerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Customer
        fields = [
            "id",
            "full_name",
            "phone",
            "email",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class LeadSerializer(serializers.ModelSerializer):
    converted_customer_id = serializers.IntegerField(read_only=True)
    assigned_to_id = serializers.PrimaryKeyRelatedField(
        source="assigned_to",
        queryset=User.objects.none(),
        required=False,
        allow_null=True,
    )
    created_by = serializers.IntegerField(source="created_by_id", read_only=True)

    class Meta:
        model = Lead
        fields = [
            "id",
            "full_name",
            "phone",
            "email",
            "source",
            "status",
            "notes",
            "assigned_to_id",
            "created_by",
            "converted_customer_id",
            "converted_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "created_by",
            "converted_customer_id",
            "converted_at",
            "created_at",
            "updated_at",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        organization = getattr(request, "organization", None)
        if organization:
            self.fields["assigned_to_id"].queryset = User.objects.filter(
                is_active=True,
                organization_memberships__organization=organization,
                organization_memberships__is_active=True,
            ).distinct()

    def validate(self, attrs):
        if self.instance and self.instance.status == Lead.Status.CONVERTED:
            raise serializers.ValidationError(
                "A converted lead is historical; update the linked customer instead."
            )
        phone = attrs.get("phone", getattr(self.instance, "phone", ""))
        email = attrs.get("email", getattr(self.instance, "email", ""))
        if not phone and not email:
            raise serializers.ValidationError(
                {"contact": "Provide at least a phone number or an email address."}
            )
        return attrs

    def validate_status(self, value):
        if value == Lead.Status.CONVERTED:
            raise serializers.ValidationError(
                "Use the convert action to turn a qualified lead into a customer."
            )
        return value


class LeadActivitySerializer(serializers.ModelSerializer):
    lead_id = serializers.IntegerField(read_only=True)
    created_by_id = serializers.IntegerField(read_only=True, allow_null=True)

    class Meta:
        model = LeadActivity
        fields = [
            "id",
            "lead_id",
            "activity_type",
            "subject",
            "body",
            "occurred_at",
            "created_by_id",
            "created_at",
        ]
        read_only_fields = ["id", "lead_id", "created_by_id", "created_at"]


class ProductSerializer(serializers.ModelSerializer):
    price = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=0)

    class Meta:
        model = Product
        fields = [
            "id",
            "name",
            "sku",
            "price",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_sku(self, value):
        organization = getattr(self.context.get("request"), "organization", None)
        if organization is None:
            return value
        products = Product.objects.filter(organization=organization, sku=value)
        if self.instance:
            products = products.exclude(pk=self.instance.pk)
        if products.exists():
            raise serializers.ValidationError("A product with this SKU already exists in this company.")
        return value
