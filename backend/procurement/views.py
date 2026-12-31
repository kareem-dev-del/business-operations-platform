from access_control.permissions import HasRoleAccess, Role
from django.core.exceptions import ValidationError as DjangoValidationError
from drf_spectacular.utils import extend_schema
from rest_framework import generics, serializers, status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from organizations.scoping import OrganizationQuerysetMixin

from .models import PurchaseOrder, PurchaseReceipt, Supplier
from .serializers import (
    PurchaseOrderCancelSerializer,
    PurchaseOrderCreateSerializer,
    PurchaseOrderReadSerializer,
    PurchaseReceiptCreateSerializer,
    PurchaseReceiptReadSerializer,
    SupplierReadSerializer,
    SupplierWriteSerializer,
)
from .services import (
    cancel_purchase_order,
    create_purchase_order,
    receive_purchase_order,
    submit_purchase_order,
)


class SupplierListCreateView(OrganizationQuerysetMixin, generics.ListCreateAPIView):
    queryset = Supplier.objects.all()
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.INVENTORY, Role.FINANCE, Role.MANAGER},
        "POST": {Role.INVENTORY, Role.MANAGER},
    }
    search_fields = ["name", "contact_name", "email", "phone"]
    ordering_fields = ["name", "created_at"]

    def get_queryset(self):
        return super().get_queryset().order_by("name", "pk")

    def get_serializer_class(self):
        if self.request.method == "POST":
            return SupplierWriteSerializer
        return SupplierReadSerializer


class SupplierDetailView(OrganizationQuerysetMixin, generics.RetrieveUpdateAPIView):
    queryset = Supplier.objects.all()
    serializer_class = SupplierReadSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.INVENTORY, Role.FINANCE, Role.MANAGER},
        "PUT": {Role.INVENTORY, Role.MANAGER},
        "PATCH": {Role.INVENTORY, Role.MANAGER},
    }

    def get_serializer_class(self):
        if self.request.method in {"PUT", "PATCH"}:
            return SupplierWriteSerializer
        return SupplierReadSerializer


class PurchaseOrderListCreateView(OrganizationQuerysetMixin, generics.ListAPIView):
    serializer_class = PurchaseOrderReadSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.INVENTORY, Role.FINANCE, Role.MANAGER},
        "POST": {Role.INVENTORY, Role.MANAGER},
    }

    def get_queryset(self):
        return PurchaseOrder.objects.filter(
            organization=self.request.organization,
        ).select_related("supplier", "created_by", "cancelled_by").prefetch_related(
            "items", "receipts__items__purchase_order_item"
        ).order_by("-created_at", "-pk")

    @extend_schema(request=PurchaseOrderCreateSerializer, responses={201: PurchaseOrderReadSerializer})
    def post(self, request):
        input_serializer = PurchaseOrderCreateSerializer(
            data=request.data,
            context={"request": request},
        )
        input_serializer.is_valid(raise_exception=True)
        data = input_serializer.validated_data
        try:
            purchase_order = create_purchase_order(
                organization=request.organization,
                supplier_id=data["supplier_id"].pk,
                items=data["items"],
                user=request.user,
                expected_delivery_date=data.get("expected_delivery_date"),
                notes=data.get("notes", ""),
            )
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc
        purchase_order = self.get_queryset().get(pk=purchase_order.pk)
        return Response(
            PurchaseOrderReadSerializer(purchase_order).data,
            status=status.HTTP_201_CREATED,
        )


class PurchaseOrderDetailView(OrganizationQuerysetMixin, generics.RetrieveAPIView):
    queryset = PurchaseOrder.objects.select_related("supplier", "created_by", "cancelled_by").prefetch_related(
        "items", "receipts__items__purchase_order_item"
    )
    serializer_class = PurchaseOrderReadSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.INVENTORY, Role.FINANCE, Role.MANAGER},
    }


class PurchaseOrderSubmitView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {"POST": {Role.INVENTORY, Role.MANAGER}}

    @extend_schema(request=None, responses={200: PurchaseOrderReadSerializer})
    def post(self, request, pk):
        try:
            purchase_order, _created = submit_purchase_order(
                organization=request.organization,
                purchase_order_id=pk,
                user=request.user,
            )
        except PurchaseOrder.DoesNotExist as exc:
            raise NotFound("Purchase order not found.") from exc
        purchase_order = PurchaseOrder.objects.select_related(
            "supplier", "created_by", "cancelled_by"
        ).prefetch_related("items", "receipts__items__purchase_order_item").get(pk=purchase_order.pk)
        return Response(PurchaseOrderReadSerializer(purchase_order).data)


class PurchaseOrderCancelView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {"POST": {Role.INVENTORY, Role.MANAGER}}

    @extend_schema(request=PurchaseOrderCancelSerializer, responses={200: PurchaseOrderReadSerializer})
    def post(self, request, pk):
        input_serializer = PurchaseOrderCancelSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        try:
            purchase_order, _created = cancel_purchase_order(
                organization=request.organization,
                purchase_order_id=pk,
                reason=input_serializer.validated_data["reason"],
                user=request.user,
            )
        except PurchaseOrder.DoesNotExist as exc:
            raise NotFound("Purchase order not found.") from exc
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc
        purchase_order = PurchaseOrder.objects.select_related(
            "supplier", "created_by", "cancelled_by"
        ).prefetch_related("items", "receipts__items__purchase_order_item").get(pk=purchase_order.pk)
        return Response(PurchaseOrderReadSerializer(purchase_order).data)


class PurchaseOrderReceiptView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {"POST": {Role.INVENTORY, Role.MANAGER}}

    @extend_schema(
        request=PurchaseReceiptCreateSerializer,
        responses={200: PurchaseReceiptReadSerializer, 201: PurchaseReceiptReadSerializer},
    )
    def post(self, request, pk):
        input_serializer = PurchaseReceiptCreateSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        data = input_serializer.validated_data
        try:
            receipt, created = receive_purchase_order(
                organization=request.organization,
                purchase_order_id=pk,
                items=data["items"],
                idempotency_key=data["idempotency_key"],
                reference=data.get("reference", ""),
                user=request.user,
            )
        except PurchaseOrder.DoesNotExist as exc:
            raise NotFound("Purchase order not found.") from exc
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc
        receipt = PurchaseReceipt.objects.select_related("received_by").prefetch_related(
            "items__purchase_order_item"
        ).get(pk=receipt.pk)
        response_status = status.HTTP_201_CREATED if created else status.HTTP_200_OK
        return Response(PurchaseReceiptReadSerializer(receipt).data, status=response_status)
