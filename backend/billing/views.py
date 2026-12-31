from access_control.permissions import HasRoleAccess, Role
from django.core.exceptions import ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import generics, permissions, serializers, status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView
from organizations.scoping import OrganizationQuerysetMixin
from procurement.models import PurchaseOrder

from sales.models import SalesOrder

from .models import Invoice, SupplierBill
from .serializers import (
    InvoiceReadSerializer, InvoiceVoidSerializer, PaymentCreateSerializer,
    PaymentReadSerializer, RefundCreateSerializer, RefundReadSerializer,
    SupplierBillCreateSerializer, SupplierBillReadSerializer,
    SupplierPaymentCreateSerializer, SupplierPaymentReadSerializer,
)
from .services import (
    issue_invoice,
    issue_supplier_bill,
    record_payment,
    record_refund,
    record_supplier_payment,
    void_invoice,
)


class InvoiceListView(OrganizationQuerysetMixin, generics.ListAPIView):
    queryset = Invoice.objects.select_related("order").prefetch_related("items", "payments", "refunds")
    serializer_class = InvoiceReadSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.FINANCE, Role.SALES, Role.MANAGER},
    }
    filterset_fields = ["status", "order_id"]
    ordering_fields = ["issued_at", "total_amount"]


class InvoiceDetailView(OrganizationQuerysetMixin, generics.RetrieveAPIView):
    queryset = Invoice.objects.select_related("order").prefetch_related("items", "payments", "refunds")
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

    @extend_schema(
        request=None,
        responses={
            status.HTTP_200_OK: InvoiceReadSerializer,
            status.HTTP_201_CREATED: InvoiceReadSerializer,
        },
        description=(
            "Issue one invoice from a fulfilled order. Repeating the request returns the "
            "existing invoice without creating duplicate invoice items or audit events."
        ),
    )
    def post(self, request, order_id):
        try:
            invoice, created = issue_invoice(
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
            "items", "payments", "refunds"
        ).get(pk=invoice.pk, organization=request.organization)
        response_status = status.HTTP_201_CREATED if created else status.HTTP_200_OK
        return Response(InvoiceReadSerializer(invoice).data, status=response_status)


class InvoicePaymentCreateView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "POST": {Role.FINANCE, Role.MANAGER},
    }

    @extend_schema(
        request=PaymentCreateSerializer,
        responses={
            status.HTTP_200_OK: PaymentReadSerializer,
            status.HTTP_201_CREATED: PaymentReadSerializer,
        },
        description=(
            "A unique idempotency key is required for each intended payment. Repeating the "
            "same key and payload returns the original payment without changing the balance."
        ),
    )
    def post(self, request, invoice_id):
        input_serializer = PaymentCreateSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        try:
            payment, created = record_payment(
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
        response_status = status.HTTP_201_CREATED if created else status.HTTP_200_OK
        return Response(PaymentReadSerializer(payment).data, status=response_status)


class InvoiceVoidView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {"POST": {Role.FINANCE, Role.MANAGER}}

    @extend_schema(request=InvoiceVoidSerializer, responses={200: InvoiceReadSerializer})
    def post(self, request, invoice_id):
        serializer = InvoiceVoidSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            invoice, _created = void_invoice(
                organization=request.organization,
                invoice_id=invoice_id,
                user=request.user,
                **serializer.validated_data,
            )
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc
        except Invoice.DoesNotExist as exc:
            raise NotFound("Invoice not found.") from exc
        invoice = Invoice.objects.select_related("order").prefetch_related(
            "items", "payments", "refunds"
        ).get(pk=invoice.pk, organization=request.organization)
        return Response(InvoiceReadSerializer(invoice).data, status=status.HTTP_200_OK)


class InvoiceRefundCreateView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {"POST": {Role.FINANCE, Role.MANAGER}}

    @extend_schema(
        request=RefundCreateSerializer,
        responses={200: RefundReadSerializer, 201: RefundReadSerializer},
        description="Record a partial or full refund. Replaying an idempotency key with the same payload is safe.",
    )
    def post(self, request, invoice_id):
        serializer = RefundCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            refund, created = record_refund(
                organization=request.organization,
                invoice_id=invoice_id,
                user=request.user,
                **serializer.validated_data,
            )
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc
        except Invoice.DoesNotExist as exc:
            raise NotFound("Invoice not found.") from exc
        response_status = status.HTTP_201_CREATED if created else status.HTTP_200_OK
        return Response(RefundReadSerializer(refund).data, status=response_status)


class SupplierBillListView(OrganizationQuerysetMixin, generics.ListAPIView):
    queryset = SupplierBill.objects.select_related("supplier", "purchase_order", "created_by").prefetch_related(
        "items", "payments"
    )
    serializer_class = SupplierBillReadSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {"GET": {Role.FINANCE, Role.MANAGER}}
    filterset_fields = ["status", "supplier_id", "purchase_order_id"]
    ordering_fields = ["issued_at", "due_date", "total_amount"]


class SupplierBillDetailView(OrganizationQuerysetMixin, generics.RetrieveAPIView):
    queryset = SupplierBill.objects.select_related("supplier", "purchase_order", "created_by").prefetch_related(
        "items", "payments"
    )
    serializer_class = SupplierBillReadSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {"GET": {Role.FINANCE, Role.MANAGER}}


class SupplierBillIssueView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {"POST": {Role.FINANCE, Role.MANAGER}}

    @extend_schema(
        request=SupplierBillCreateSerializer,
        responses={200: SupplierBillReadSerializer, 201: SupplierBillReadSerializer},
    )
    def post(self, request, purchase_order_id):
        serializer = SupplierBillCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            bill, created = issue_supplier_bill(
                organization=request.organization,
                purchase_order_id=purchase_order_id,
                user=request.user,
                **serializer.validated_data,
            )
        except PurchaseOrder.DoesNotExist as exc:
            raise NotFound("Purchase order not found.") from exc
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc
        bill = SupplierBill.objects.select_related(
            "supplier", "purchase_order", "created_by"
        ).prefetch_related("items", "payments").get(pk=bill.pk, organization=request.organization)
        response_status = status.HTTP_201_CREATED if created else status.HTTP_200_OK
        return Response(SupplierBillReadSerializer(bill).data, status=response_status)


class SupplierPaymentCreateView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {"POST": {Role.FINANCE, Role.MANAGER}}

    @extend_schema(
        request=SupplierPaymentCreateSerializer,
        responses={200: SupplierPaymentReadSerializer, 201: SupplierPaymentReadSerializer},
        description="Record a partial or final supplier payment; retries with the same key are safe.",
    )
    def post(self, request, bill_id):
        serializer = SupplierPaymentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            payment, created = record_supplier_payment(
                organization=request.organization,
                bill_id=bill_id,
                user=request.user,
                **serializer.validated_data,
            )
        except SupplierBill.DoesNotExist as exc:
            raise NotFound("Supplier bill not found.") from exc
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc
        response_status = status.HTTP_201_CREATED if created else status.HTTP_200_OK
        return Response(SupplierPaymentReadSerializer(payment).data, status=response_status)
