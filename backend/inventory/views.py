from access_control.permissions import HasRoleAccess, Role
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import generics, permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView
from organizations.scoping import OrganizationQuerysetMixin

from crm.models import Product

from .models import StockBalance, StockMovement
from .serializers import (
    StockBalanceSerializer,
    StockMovementSerializer,
    StockReceiptResponseSerializer,
    StockReceiptSerializer,
)
from .services import receive_stock


class StockReceiptView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "POST": {Role.INVENTORY, Role.MANAGER},
    }

    @extend_schema(
        request=StockReceiptSerializer,
        responses={201: StockReceiptResponseSerializer},
        description="Receive stock for an active product and record the movement.",
    )
    def post(self, request):
        serializer = StockReceiptSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        balance, movement = receive_stock(
            organization=request.organization,
            product_id=data["product"].pk,
            quantity=data["quantity"],
            reason=data["reason"],
            reference=data.get("reference", ""),
            user=request.user,
        )

        return Response(
            {
                "product_id": balance.product_id,
                "quantity_on_hand": balance.quantity_on_hand,
                "quantity_reserved": balance.quantity_reserved,
                "quantity_available": balance.quantity_available,
                "movement_id": movement.pk,
            },
            status=status.HTTP_201_CREATED,
        )


class StockBalanceDetailView(OrganizationQuerysetMixin, generics.RetrieveAPIView):
    queryset = StockBalance.objects.select_related("product")
    serializer_class = StockBalanceSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.INVENTORY, Role.SALES, Role.FINANCE, Role.MANAGER},
    }
    lookup_field = "product_id"


class StockMovementListView(generics.ListAPIView):
    serializer_class = StockMovementSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.INVENTORY, Role.SALES, Role.FINANCE, Role.MANAGER},
    }

    def get_queryset(self):
        product_id = self.kwargs["product_id"]
        get_object_or_404(
            Product,
            pk=product_id,
            organization=self.request.organization,
        )
        return StockMovement.objects.filter(
            organization=self.request.organization,
            product_id=product_id,
        ).select_related(
            "product", "created_by"
        )
