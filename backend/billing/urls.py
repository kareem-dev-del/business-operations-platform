from django.urls import path

from .views import InvoiceDetailView, InvoiceIssueView, InvoiceListView, InvoicePaymentCreateView

urlpatterns = [
    path("invoices/", InvoiceListView.as_view(), name="invoice-list"),
    path("invoices/<int:pk>/", InvoiceDetailView.as_view(), name="invoice-detail"),
    path("orders/<int:order_id>/invoice/", InvoiceIssueView.as_view(), name="invoice-issue"),
    path("invoices/<int:invoice_id>/payments/", InvoicePaymentCreateView.as_view(), name="invoice-payment-create"),
]
