from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum

from audit.services import record_event

from sales.models import SalesOrder, SalesOrderItem

from .models import Invoice, InvoiceItem, Payment


@transaction.atomic
def issue_invoice(*, organization, order_id, user):
    """Create one immutable invoice snapshot for a fulfilled sales order."""
    order = SalesOrder.objects.select_for_update().get(
        pk=order_id,
        organization=organization,
    )
    if order.status != SalesOrder.Status.FULFILLED:
        raise ValidationError({"order": "Only fulfilled orders can be invoiced."})
    if Invoice.objects.filter(order=order).exists():
        raise ValidationError({"order": "This sales order already has an invoice."})

    items = list(
        SalesOrderItem.objects.select_for_update()
        .filter(order=order)
        .select_related("product")
        .order_by("pk")
    )
    if not items:
        raise ValidationError({"items": "An invoice needs at least one order item."})

    total_amount = sum(
        (item.unit_price * item.quantity for item in items),
        start=Decimal("0.00"),
    )
    invoice = Invoice.objects.create(
        organization=organization,
        order=order,
        invoice_number=f"INV-{order.pk:06d}",
        total_amount=total_amount,
        created_by=user,
    )
    InvoiceItem.objects.bulk_create(
        [
            InvoiceItem(
                invoice=invoice,
                order_item=item,
                product_name=item.product_name,
                product_sku=item.product_sku,
                quantity=item.quantity,
                unit_price=item.unit_price,
            )
            for item in items
        ]
    )
    record_event(
        organization=organization,
        action="invoice.issued",
        entity_type="invoice",
        entity_id=invoice.pk,
        summary=f"Invoice {invoice.invoice_number} was issued.",
        actor=user,
        metadata={"order_id": order.pk, "total_amount": str(total_amount)},
    )
    return invoice


@transaction.atomic
def record_payment(*, organization, invoice_id, amount, method, reference="", user):
    """Record a payment while preventing concurrent overpayment."""
    invoice = Invoice.objects.select_for_update().get(
        pk=invoice_id,
        organization=organization,
    )
    if invoice.status == Invoice.Status.VOID:
        raise ValidationError({"invoice": "A void invoice cannot receive payments."})
    if amount <= 0:
        raise ValidationError({"amount": "Payment amount must be greater than zero."})

    paid_amount = invoice.payments.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    remaining = invoice.total_amount - paid_amount
    if amount > remaining:
        raise ValidationError(
            {"amount": f"Payment exceeds the remaining balance of {remaining:.2f}."}
        )

    payment = Payment.objects.create(
        invoice=invoice,
        amount=amount,
        method=method,
        reference=reference,
        recorded_by=user,
    )
    paid_amount += amount
    invoice.status = (
        Invoice.Status.PAID
        if paid_amount == invoice.total_amount
        else Invoice.Status.PARTIALLY_PAID
    )
    invoice.save(update_fields=["status"])
    record_event(
        organization=organization,
        action="payment.recorded",
        entity_type="invoice",
        entity_id=invoice.pk,
        summary=f"Payment recorded for invoice {invoice.invoice_number}.",
        actor=user,
        metadata={
            "payment_id": payment.pk,
            "amount": str(amount),
            "method": method,
            "invoice_status": invoice.status,
        },
    )
    return payment
