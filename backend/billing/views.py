from access_control.permissions import HasRoleAccess, Role
from django.core.exceptions import ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import generics, permissions, serializers, status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView
from organizations.scoping import OrganizationQuerysetMixin

from sales.models import SalesOrder

from .models import Invoice
from .serializers import InvoiceReadSerializer, PaymentCreateSerializer, PaymentReadSerializer
from .services import issue_invoice, record_payment


class InvoiceListView(OrganizationQuerysetMixin, generics.ListAPIView):
    queryset = Invoice.objects.select_related("order").prefetch_related("items", "payments")
    serializer_class = InvoiceReadSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.FINANCE, Role.SALES, Role.MANAGER},
    }
    filterset_fields = ["status", "order_id"]
    ordering_fields = ["issued_at", "total_amount"]


class InvoiceDetailView(OrganizationQuerysetMixin, generics.RetrieveAPIView):
    queryset = Invoice.objects.select_related("order").prefetch_related("items", "payments")
    serializer_class = InvoiceReadSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.FINANCE, Role.SALES, Role.MANAGER},
    }


class InvoiceIssueView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "POST": {Role.FINANCE, Role.SALES, Role.MANAGER},
    }

    @extend_schema(request=None, responses={status.HTTP_201_CREATED: InvoiceReadSerializer})
    def post(self, request, order_id):
        try:
            invoice = issue_invoice(
                organization=request.organization,
                order_id=order_id,
                user=request.user,
            )
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc
        except SalesOrder.DoesNotExist as exc:
            raise NotFound("Sales order not found.") from exc
        invoice = Invoice.objects.select_related("order").prefetch_related(
            "items", "payments"
        ).get(pk=invoice.pk, organization=request.organization)
        return Response(InvoiceReadSerializer(invoice).data, status=status.HTTP_201_CREATED)


class InvoicePaymentCreateView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "POST": {Role.FINANCE, Role.MANAGER},
    }

    @extend_schema(request=PaymentCreateSerializer, responses={status.HTTP_201_CREATED: PaymentReadSerializer})
    def post(self, request, invoice_id):
        input_serializer = PaymentCreateSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        try:
            payment = record_payment(
                organization=request.organization,
                invoice_id=invoice_id,
                user=request.user,
                **input_serializer.validated_data,
            )
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc
        except Invoice.DoesNotExist as exc:
            raise NotFound("Invoice not found.") from exc
        return Response(PaymentReadSerializer(payment).data, status=status.HTTP_201_CREATED)
