from django.urls import path

from .views import LowStockReportView, OverviewReportView, SalesPerformanceReportView

urlpatterns = [
    path("overview/", OverviewReportView.as_view(), name="reports-overview"),
    path("inventory/low-stock/", LowStockReportView.as_view(), name="reports-low-stock"),
    path("sales/performance/", SalesPerformanceReportView.as_view(), name="reports-sales-performance"),
]
