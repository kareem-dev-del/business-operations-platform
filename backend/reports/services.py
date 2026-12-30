from django.db.models import Count, F, Sum

from billing.models import Invoice, Payment, Refund
from crm.models import Customer, Product
from helpdesk.models import Ticket
from inventory.models import StockBalance
from sales.models import SalesOrder


def get_overview_report(*, organization):
    order_counts = {status: 0 for status, _label in SalesOrder.Status.choices}
    for row in SalesOrder.objects.filter(organization=organization).values("status").annotate(total=Count("pk")):
        order_counts[row["status"]] = row["total"]

    ticket_counts = {status: 0 for status, _label in Ticket.Status.choices}
    for row in Ticket.objects.filter(organization=organization).values("status").annotate(total=Count("pk")):
        ticket_counts[row["status"]] = row["total"]

    valid_invoices = Invoice.objects.filter(organization=organization).exclude(status=Invoice.Status.VOID)
    invoiced_total = valid_invoices.aggregate(total=Sum("total_amount"))["total"] or 0
    payments_received = Payment.objects.filter(invoice__in=valid_invoices).aggregate(
        total=Sum("amount")
    )["total"] or 0
    refunds_issued = Refund.objects.filter(invoice__in=valid_invoices).aggregate(
        total=Sum("amount")
    )["total"] or 0
    payments_received -= refunds_issued

    stock = StockBalance.objects.filter(organization=organization).aggregate(
        on_hand=Sum("quantity_on_hand"),
        reserved=Sum("quantity_reserved"),
    )
    on_hand = stock["on_hand"] or 0
    reserved = stock["reserved"] or 0

    return {
        "customers_count": Customer.objects.filter(organization=organization).count(),
        "active_products_count": Product.objects.filter(organization=organization, is_active=True).count(),
        "sales_orders_by_status": order_counts,
        "invoices_count": valid_invoices.count(),
        "invoiced_total": invoiced_total,
        "payments_received": payments_received,
        "refunds_issued": refunds_issued,
        "outstanding_balance": invoiced_total - payments_received,
        "inventory_quantity_on_hand": on_hand,
        "inventory_quantity_reserved": reserved,
        "inventory_quantity_available": on_hand - reserved,
        "tickets_by_status": ticket_counts,
    }


def get_low_stock_report(*, organization, threshold):
    available_expression = F("quantity_on_hand") - F("quantity_reserved")
    rows = StockBalance.objects.filter(organization=organization).annotate(available=available_expression)
    rows = rows.filter(available__lte=threshold).select_related("product")
    rows = rows.order_by("available", "product__sku").values(
        "product_id",
        "quantity_on_hand",
        "quantity_reserved",
        "available",
        product_name=F("product__name"),
        sku=F("product__sku"),
    )
    return list(rows)
