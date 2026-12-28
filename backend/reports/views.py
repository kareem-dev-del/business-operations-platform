from access_control.permissions import HasRoleAccess, Role
from drf_spectacular.utils import extend_schema
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import (
    LowStockQuerySerializer,
    LowStockReportSerializer,
    OverviewReportSerializer,
)
from .services import get_low_stock_report, get_overview_report


class OverviewReportView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.FINANCE, Role.MANAGER},
    }

    @extend_schema(responses=OverviewReportSerializer)
    def get(self, request):
        return Response(
            OverviewReportSerializer(
                get_overview_report(organization=request.organization)
            ).data
        )


class LowStockReportView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.INVENTORY, Role.MANAGER},
    }

    @extend_schema(parameters=[LowStockQuerySerializer], responses=LowStockReportSerializer)
    def get(self, request):
        query = LowStockQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        threshold = query.validated_data["threshold"]
        products = get_low_stock_report(
            organization=request.organization,
            threshold=threshold,
        )
        data = {"threshold": threshold, "count": len(products), "products": products}
        return Response(LowStockReportSerializer(data).data)
