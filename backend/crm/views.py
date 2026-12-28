from django.db import transaction
from rest_framework import generics, permissions

from access_control.permissions import HasRoleAccess, Role
from audit.services import record_event
from organizations.scoping import OrganizationQuerysetMixin

from .models import Customer, Product
from .serializers import CustomerSerializer, ProductSerializer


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
