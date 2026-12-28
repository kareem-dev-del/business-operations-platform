from django.urls import path

from .views import StockBalanceDetailView, StockMovementListView, StockReceiptView


urlpatterns = [
    path("receipts/", StockReceiptView.as_view(), name="stock-receipt"),
    path(
        "balances/<int:product_id>/",
        StockBalanceDetailView.as_view(),
        name="stock-balance-detail",
    ),
    path(
        "products/<int:product_id>/movements/",
        StockMovementListView.as_view(),
        name="stock-movement-list",
    ),
]
