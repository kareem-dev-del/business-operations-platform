from django.urls import path

from .views import (
    PurchaseOrderCancelView,
    PurchaseOrderDetailView,
    PurchaseOrderListCreateView,
    PurchaseOrderReceiptView,
    PurchaseOrderSubmitView,
    SupplierDetailView,
    SupplierListCreateView,
)

urlpatterns = [
    path("suppliers/", SupplierListCreateView.as_view(), name="supplier-list-create"),
    path("suppliers/<int:pk>/", SupplierDetailView.as_view(), name="supplier-detail"),
    path("purchase-orders/", PurchaseOrderListCreateView.as_view(), name="purchase-order-list-create"),
    path("purchase-orders/<int:pk>/", PurchaseOrderDetailView.as_view(), name="purchase-order-detail"),
    path("purchase-orders/<int:pk>/submit/", PurchaseOrderSubmitView.as_view(), name="purchase-order-submit"),
    path("purchase-orders/<int:pk>/cancel/", PurchaseOrderCancelView.as_view(), name="purchase-order-cancel"),
    path("purchase-orders/<int:pk>/receipts/", PurchaseOrderReceiptView.as_view(), name="purchase-order-receipt"),
]
