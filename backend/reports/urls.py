from django.urls import path

from .views import LowStockReportView, OverviewReportView

urlpatterns = [
    path("overview/", OverviewReportView.as_view(), name="reports-overview"),
    path("inventory/low-stock/", LowStockReportView.as_view(), name="reports-low-stock"),
]
