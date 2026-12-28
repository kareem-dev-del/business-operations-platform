from access_control.permissions import HasRoleAccess, Role
from django.core.exceptions import ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import generics, permissions, serializers, status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView
from organizations.scoping import OrganizationQuerysetMixin

from .models import SalesOrder
from .serializers import SalesOrderCreateSerializer, SalesOrderReadSerializer
from .services import cancel_sales_order, confirm_sales_order, fulfill_sales_order


def serialize_order(order):
    order = SalesOrder.objects.select_related("customer").prefetch_related(
        "items__product"
    ).get(pk=order.pk, organization=order.organization)
    return SalesOrderReadSerializer(order).data


class SalesOrderListCreateView(OrganizationQuerysetMixin, generics.ListCreateAPIView):
    queryset = SalesOrder.objects.select_related("customer").prefetch_related(
        "items__product"
    ).order_by("-created_at")
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "POST": {Role.SALES, Role.MANAGER},
        "GET": {Role.SALES, Role.INVENTORY, Role.FINANCE, Role.SUPPORT, Role.MANAGER},
    }

    def get_serializer_class(self):
        if self.request.method == "POST":
            return SalesOrderCreateSerializer
        return SalesOrderReadSerializer

    def create(self, request, *args, **kwargs):
        input_serializer = self.get_serializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        order = input_serializer.save()
        return Response(serialize_order(order), status=status.HTTP_201_CREATED)


class SalesOrderDetailView(OrganizationQuerysetMixin, generics.RetrieveAPIView):
    queryset = SalesOrder.objects.select_related("customer").prefetch_related(
        "items__product"
    )
    serializer_class = SalesOrderReadSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.SALES, Role.INVENTORY, Role.FINANCE, Role.SUPPORT, Role.MANAGER},
    }


class SalesOrderConfirmView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "POST": {Role.SALES, Role.MANAGER},
    }

    @extend_schema(
        request=None,
        responses={status.HTTP_200_OK: SalesOrderReadSerializer},
        description="Confirm a draft sales order and reserve all required stock atomically.",
    )
    def post(self, request, pk):
        return self._run_action(
            pk,
            confirm_sales_order,
            user=request.user,
            organization=request.organization,
        )

    @staticmethod
    def _run_action(pk, action, user=None, organization=None):
        get_object_or_404(SalesOrder, pk=pk, organization=organization)
        try:
            order = action(order_id=pk, user=user, organization=organization)
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc
        except SalesOrder.DoesNotExist as exc:
            raise NotFound("Sales order not found.") from exc
        return Response(serialize_order(order), status=status.HTTP_200_OK)


class SalesOrderCancelView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "POST": {Role.SALES, Role.MANAGER},
    }

    @extend_schema(
        request=None,
        responses={status.HTTP_200_OK: SalesOrderReadSerializer},
        description="Cancel a draft or confirmed order and release active reservations atomically.",
    )
    def post(self, request, pk):
        return SalesOrderConfirmView._run_action(
            pk,
            cancel_sales_order,
            user=request.user,
            organization=request.organization,
        )


class SalesOrderFulfillView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "POST": {Role.INVENTORY, Role.MANAGER},
    }

    @extend_schema(
        request=None,
        responses={status.HTTP_200_OK: SalesOrderReadSerializer},
        description="Deliver a confirmed sales order, decrement stock, and record delivery movements atomically.",
    )
    def post(self, request, pk):
        return self._run_fulfillment(request, pk)

    @staticmethod
    def _run_fulfillment(request, pk):
        get_object_or_404(SalesOrder, pk=pk, organization=request.organization)
        try:
            order = fulfill_sales_order(
                order_id=pk,
                user=request.user,
                organization=request.organization,
            )
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc
        except SalesOrder.DoesNotExist as exc:
            raise NotFound("Sales order not found.") from exc
        return Response(serialize_order(order), status=status.HTTP_200_OK)
