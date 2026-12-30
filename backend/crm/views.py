from django.db import transaction
from django.core.exceptions import ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import generics, permissions, serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from access_control.permissions import HasRoleAccess, Role
from audit.services import record_event
from organizations.scoping import OrganizationQuerysetMixin

from .models import Customer, Lead, LeadActivity, Product
from .serializers import (
    CustomerSerializer,
    LeadActivitySerializer,
    LeadSerializer,
    ProductSerializer,
)
from .services import convert_lead_to_customer


class LeadListCreateView(OrganizationQuerysetMixin, generics.ListCreateAPIView):
    queryset = Lead.objects.select_related("assigned_to", "created_by")
    serializer_class = LeadSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.SALES, Role.MANAGER},
        "POST": {Role.SALES, Role.MANAGER},
    }
    search_fields = ["full_name", "phone", "email"]
    ordering_fields = ["created_at", "updated_at", "full_name", "status"]

    def get_queryset(self):
        queryset = super().get_queryset()
        status_value = self.request.query_params.get("status")
        if status_value:
            if status_value not in Lead.Status.values:
                raise ValidationError({"status": "Unsupported lead status."})
            queryset = queryset.filter(status=status_value)
        source_value = self.request.query_params.get("source")
        if source_value:
            if source_value not in Lead.Source.values:
                raise ValidationError({"source": "Unsupported lead source."})
            queryset = queryset.filter(source=source_value)
        return queryset

    @transaction.atomic
    def perform_create(self, serializer):
        lead = serializer.save(
            organization=self.request.organization,
            created_by=self.request.user,
        )
        record_event(
            organization=self.request.organization,
            action="lead.created",
            entity_type="lead",
            entity_id=lead.pk,
            summary=f"Lead {lead.pk} was created.",
            actor=self.request.user,
            metadata={"source": lead.source, "status": lead.status},
        )


class LeadDetailView(OrganizationQuerysetMixin, generics.RetrieveUpdateAPIView):
    queryset = Lead.objects.select_related("assigned_to", "created_by")
    serializer_class = LeadSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.SALES, Role.MANAGER},
        "PUT": {Role.SALES, Role.MANAGER},
        "PATCH": {Role.SALES, Role.MANAGER},
    }

    @transaction.atomic
    def perform_update(self, serializer):
        lead = serializer.save()
        record_event(
            organization=self.request.organization,
            action="lead.updated",
            entity_type="lead",
            entity_id=lead.pk,
            summary=f"Lead {lead.pk} was updated.",
            actor=self.request.user,
            metadata={"source": lead.source, "status": lead.status},
        )


class LeadConvertView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "POST": {Role.SALES, Role.MANAGER},
    }

    @extend_schema(
        request=None,
        responses={status.HTTP_200_OK: LeadSerializer, status.HTTP_201_CREATED: LeadSerializer},
        description="Convert a qualified lead into a customer. Retrying returns the same linked customer.",
    )
    def post(self, request, pk):
        try:
            lead, created = convert_lead_to_customer(
                organization=request.organization,
                lead_id=pk,
                user=request.user,
            )
        except Lead.DoesNotExist as exc:
            raise NotFound("Lead not found.") from exc
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc

        response_status = status.HTTP_201_CREATED if created else status.HTTP_200_OK
        return Response(LeadSerializer(lead, context={"request": request}).data, status=response_status)


class LeadActivityListCreateView(generics.ListCreateAPIView):
    serializer_class = LeadActivitySerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.SALES, Role.MANAGER},
        "POST": {Role.SALES, Role.MANAGER},
    }

    def get_lead(self):
        if not hasattr(self, "_lead"):
            self._lead = get_object_or_404(
                Lead,
                pk=self.kwargs["pk"],
                organization=self.request.organization,
            )
        return self._lead

    def get_queryset(self):
        lead = self.get_lead()
        return LeadActivity.objects.filter(
            organization=self.request.organization,
            lead=lead,
        ).select_related("created_by")

    @transaction.atomic
    def perform_create(self, serializer):
        lead = self.get_lead()
        if lead.status == Lead.Status.CONVERTED:
            raise serializers.ValidationError(
                "Converted leads are read-only; record future activity against the customer."
            )
        activity = serializer.save(
            organization=self.request.organization,
            lead=lead,
            created_by=self.request.user,
        )
        record_event(
            organization=self.request.organization,
            action="lead.activity_created",
            entity_type="lead_activity",
            entity_id=activity.pk,
            summary=f"Activity {activity.pk} was recorded for lead {lead.pk}.",
            actor=self.request.user,
            metadata={"lead_id": lead.pk, "activity_type": activity.activity_type},
        )


class CustomerListCreateView(OrganizationQuerysetMixin, generics.ListCreateAPIView):
    queryset = Customer.objects.all().order_by("full_name")
    serializer_class = CustomerSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.SALES, Role.SUPPORT, Role.FINANCE, Role.INVENTORY, Role.MANAGER},
        "POST": {Role.SALES, Role.MANAGER},
    }
    search_fields = ["full_name", "phone", "email"]
    ordering_fields = ["full_name", "created_at"]

    @transaction.atomic
    def perform_create(self, serializer):
        customer = serializer.save(organization=self.request.organization)
        record_event(
            action="customer.created",
            entity_type="customer",
            entity_id=customer.pk,
            summary=f"Customer {customer.pk} was created.",
            actor=self.request.user,
            organization=self.request.organization,
        )


class CustomerDetailView(OrganizationQuerysetMixin, generics.RetrieveUpdateAPIView):
    queryset = Customer.objects.all()
    serializer_class = CustomerSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.SALES, Role.SUPPORT, Role.FINANCE, Role.INVENTORY, Role.MANAGER},
        "PUT": {Role.SALES, Role.MANAGER},
        "PATCH": {Role.SALES, Role.MANAGER},
    }

    @transaction.atomic
    def perform_update(self, serializer):
        customer = serializer.save()
        record_event(
            action="customer.updated",
            entity_type="customer",
            entity_id=customer.pk,
            summary=f"Customer {customer.pk} was updated.",
            actor=self.request.user,
            organization=self.request.organization,
        )


class ProductListCreateView(OrganizationQuerysetMixin, generics.ListCreateAPIView):
    queryset = Product.objects.all().order_by("name")
    serializer_class = ProductSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.SALES, Role.SUPPORT, Role.FINANCE, Role.INVENTORY, Role.MANAGER},
        "POST": {Role.INVENTORY, Role.MANAGER},
    }
    search_fields = ["name", "sku"]
    ordering_fields = ["name", "price", "created_at"]

    @transaction.atomic
    def perform_create(self, serializer):
        product = serializer.save(organization=self.request.organization)
        record_event(
            action="product.created",
            entity_type="product",
            entity_id=product.pk,
            summary=f"Product {product.sku} was created.",
            actor=self.request.user,
            organization=self.request.organization,
            metadata={"sku": product.sku},
        )


class ProductDetailView(OrganizationQuerysetMixin, generics.RetrieveUpdateAPIView):
    queryset = Product.objects.all()
    serializer_class = ProductSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.SALES, Role.SUPPORT, Role.FINANCE, Role.INVENTORY, Role.MANAGER},
        "PUT": {Role.INVENTORY, Role.MANAGER},
        "PATCH": {Role.INVENTORY, Role.MANAGER},
    }

    @transaction.atomic
    def perform_update(self, serializer):
        product = serializer.save()
        record_event(
            action="product.updated",
            entity_type="product",
            entity_id=product.pk,
            summary=f"Product {product.sku} was updated.",
            actor=self.request.user,
            organization=self.request.organization,
            metadata={"sku": product.sku},
        )
