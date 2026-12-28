from django.db import transaction
from django.contrib.auth import get_user_model
from rest_framework import serializers

from audit.services import record_event
from crm.models import Customer
from sales.models import SalesOrder

from .models import Ticket, TicketComment

User = get_user_model()


class TicketCreateSerializer(serializers.Serializer):
    customer_id = serializers.PrimaryKeyRelatedField(queryset=Customer.objects.none())
    sales_order_id = serializers.PrimaryKeyRelatedField(queryset=SalesOrder.objects.none(), required=False, allow_null=True)
    subject = serializers.CharField(max_length=200)
    description = serializers.CharField()
    priority = serializers.ChoiceField(choices=Ticket.Priority.choices, default=Ticket.Priority.NORMAL)
    assigned_to_id = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.none(), source="assigned_to", required=False, allow_null=True
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        organization = getattr(request, "organization", None)
        if organization:
            self.fields["customer_id"].queryset = Customer.objects.filter(
                organization=organization
            )
            self.fields["sales_order_id"].queryset = SalesOrder.objects.filter(
                organization=organization
            )
            self.fields["assigned_to_id"].queryset = User.objects.filter(
                is_active=True,
                organization_memberships__organization=organization,
                organization_memberships__is_active=True,
            )

    def validate(self, attrs):
        order = attrs.get("sales_order_id")
        customer = attrs["customer_id"]
        if order and order.customer_id != customer.pk:
            raise serializers.ValidationError({"sales_order_id": "The selected order belongs to another customer."})
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        customer = validated_data.pop("customer_id")
        order = validated_data.pop("sales_order_id", None)
        ticket = Ticket.objects.create(
            organization=self.context["request"].organization,
            customer=customer,
            sales_order=order,
            created_by=self.context["request"].user,
            **validated_data,
        )
        record_event(
            organization=ticket.organization,
            action="ticket.created",
            entity_type="ticket",
            entity_id=ticket.pk,
            summary=f"Support ticket {ticket.pk} was created.",
            actor=ticket.created_by,
            metadata={"priority": ticket.priority, "sales_order_id": ticket.sales_order_id},
        )
        return ticket


class TicketCommentReadSerializer(serializers.ModelSerializer):
    author_name = serializers.CharField(source="author.username", read_only=True)

    class Meta:
        model = TicketComment
        fields = ["id", "author", "author_name", "body", "created_at"]
        read_only_fields = fields


class TicketReadSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.full_name", read_only=True)
    assigned_to_name = serializers.CharField(source="assigned_to.username", read_only=True, allow_null=True)
    comments = TicketCommentReadSerializer(many=True, read_only=True)

    class Meta:
        model = Ticket
        fields = [
            "id", "customer_id", "customer_name", "sales_order_id", "subject", "description",
            "status", "priority", "created_by", "assigned_to", "assigned_to_name", "comments",
            "created_at", "updated_at",
        ]
        read_only_fields = fields


class TicketStatusUpdateSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=Ticket.Status.choices)


class TicketCommentCreateSerializer(serializers.Serializer):
    body = serializers.CharField(trim_whitespace=True, min_length=1)
