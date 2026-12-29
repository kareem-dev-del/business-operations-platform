from django.urls import path

from .views import (
    QuotationDetailView,
    QuotationListCreateView,
    QuotationActionView,
    SalesOrderCancelView,
    SalesOrderConfirmView,
    SalesOrderDetailView,
    SalesOrderFulfillView,
    SalesOrderListCreateView,
)


urlpatterns = [
    path("quotations/", QuotationListCreateView.as_view(), name="quotation-list-create"),
    path("quotations/<int:pk>/<str:action>/", QuotationActionView.as_view(), name="quotation-action"),
    path("quotations/<int:pk>/", QuotationDetailView.as_view(), name="quotation-detail"),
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
