from datetime import datetime, time, timedelta
from decimal import Decimal

from django.db.models import Count, DecimalField, F, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from billing.models import Invoice, Payment, Refund, SupplierBill, SupplierPayment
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
    supplier_bills = SupplierBill.objects.filter(organization=organization)
    supplier_bills_total = supplier_bills.aggregate(total=Sum("total_amount"))["total"] or 0
    supplier_payments_made = SupplierPayment.objects.filter(bill__in=supplier_bills).aggregate(
        total=Sum("amount")
    )["total"] or 0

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
        "supplier_bills_count": supplier_bills.count(),
        "supplier_bills_total": supplier_bills_total,
        "supplier_payments_made": supplier_payments_made,
        "accounts_payable": supplier_bills_total - supplier_payments_made,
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


def get_sales_performance_report(*, organization, start_date, end_date, status=None):
    """Summarize snapshot order value by status for an inclusive creation-date range."""
    start_at = timezone.make_aware(datetime.combine(start_date, time.min))
    end_at = timezone.make_aware(datetime.combine(end_date + timedelta(days=1), time.min))
    orders = SalesOrder.objects.filter(
        organization=organization,
        created_at__gte=start_at,
        created_at__lt=end_at,
    )
    if status:
        orders = orders.filter(status=status)

    money_field = DecimalField(max_digits=14, decimal_places=2)
    order_values = (
        orders.values("status")
        .annotate(
            order_count=Count("pk", distinct=True),
            sales_value=Coalesce(
                Sum(
                    F("items__quantity") * F("items__unit_price"),
                    output_field=money_field,
                ),
                Value(Decimal("0.00"), output_field=money_field),
                output_field=money_field,
            ),
        )
        .order_by()
    )
    by_status = {
        order_status: {"order_count": 0, "sales_value": Decimal("0.00")}
        for order_status, _label in SalesOrder.Status.choices
    }
    total_orders = 0
    sales_value = Decimal("0.00")
    for row in order_values:
        by_status[row["status"]] = {
            "order_count": row["order_count"],
            "sales_value": row["sales_value"],
        }
        total_orders += row["order_count"]
        sales_value += row["sales_value"]

    average_order_value = sales_value / total_orders if total_orders else Decimal("0.00")
    return {
        "start_date": start_date,
        "end_date": end_date,
        "total_orders": total_orders,
        "sales_value": sales_value,
        "average_order_value": average_order_value,
        "orders_by_status": by_status,
    }
