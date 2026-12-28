from django.urls import path

from .views import (
    SalesOrderCancelView,
    SalesOrderConfirmView,
    SalesOrderDetailView,
    SalesOrderFulfillView,
    SalesOrderListCreateView,
)


urlpatterns = [
    path("orders/", SalesOrderListCreateView.as_view(), name="sales-order-list-create"),
    path("orders/<int:pk>/", SalesOrderDetailView.as_view(), name="sales-order-detail"),
    path(
        "orders/<int:pk>/confirm/",
        SalesOrderConfirmView.as_view(),
        name="sales-order-confirm",
    ),
    path(
        "orders/<int:pk>/cancel/",
        SalesOrderCancelView.as_view(),
        name="sales-order-cancel",
    ),
    path(
        "orders/<int:pk>/fulfill/",
        SalesOrderFulfillView.as_view(),
        name="sales-order-fulfill",
    ),
]
