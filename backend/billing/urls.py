from django.urls import path

from .views import (
    InvoiceDetailView, InvoiceIssueView, InvoiceListView, InvoicePaymentCreateView,
    InvoiceRefundCreateView, InvoiceVoidView, SupplierBillDetailView,
    SupplierBillIssueView, SupplierBillListView, SupplierPaymentCreateView,
)

urlpatterns = [
    path("invoices/", InvoiceListView.as_view(), name="invoice-list"),
    path("invoices/<int:pk>/", InvoiceDetailView.as_view(), name="invoice-detail"),
    path("orders/<int:order_id>/invoice/", InvoiceIssueView.as_view(), name="invoice-issue"),
    path("invoices/<int:invoice_id>/payments/", InvoicePaymentCreateView.as_view(), name="invoice-payment-create"),
    path("invoices/<int:invoice_id>/void/", InvoiceVoidView.as_view(), name="invoice-void"),
    path("invoices/<int:invoice_id>/refunds/", InvoiceRefundCreateView.as_view(), name="invoice-refund-create"),
    path("purchase-orders/<int:purchase_order_id>/supplier-bill/", SupplierBillIssueView.as_view(), name="supplier-bill-issue"),
    path("supplier-bills/", SupplierBillListView.as_view(), name="supplier-bill-list"),
    path("supplier-bills/<int:pk>/", SupplierBillDetailView.as_view(), name="supplier-bill-detail"),
    path("supplier-bills/<int:bill_id>/payments/", SupplierPaymentCreateView.as_view(), name="supplier-payment-create"),
]
