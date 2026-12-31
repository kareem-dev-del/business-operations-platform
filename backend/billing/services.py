from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from audit.services import record_event

from sales.models import SalesOrder, SalesOrderItem

from procurement.models import PurchaseOrder, PurchaseOrderItem, Supplier

from .models import (
    Invoice,
    InvoiceItem,
    Payment,
    Refund,
    SupplierBill,
    SupplierBillItem,
    SupplierPayment,
)


def _invoice_net_paid(invoice):
    payments = invoice.payments.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    refunds = invoice.refunds.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    return payments - refunds


def _update_invoice_payment_status(invoice):
    net_paid = _invoice_net_paid(invoice)
    if net_paid <= 0:
        invoice.status = Invoice.Status.ISSUED
    elif net_paid >= invoice.total_amount:
        invoice.status = Invoice.Status.PAID
    else:
        invoice.status = Invoice.Status.PARTIALLY_PAID
    invoice.save(update_fields=["status"])


@transaction.atomic
def issue_invoice(*, organization, order_id, user):
    """Issue one invoice; repeated requests return the existing invoice."""
    order = SalesOrder.objects.select_for_update().get(
        pk=order_id,
        organization=organization,
    )
    if order.status != SalesOrder.Status.FULFILLED:
        raise ValidationError({"order": "Only fulfilled orders can be invoiced."})
    existing_invoice = Invoice.objects.filter(order=order).first()
    if existing_invoice:
        return existing_invoice, False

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
    return invoice, True


@transaction.atomic
def record_payment(
    *,
    organization,
    invoice_id,
    amount,
    method,
    reference="",
    idempotency_key=None,
    user,
):
    """Record one payment; replaying a key with the same payload is harmless."""
    invoice = Invoice.objects.select_for_update().get(
        pk=invoice_id,
        organization=organization,
    )
    if idempotency_key is not None:
        existing = Payment.objects.filter(
            invoice=invoice,
            idempotency_key=idempotency_key,
        ).first()
        if existing:
            same_request = (
                existing.amount == amount
                and existing.method == method
                and existing.reference == reference
            )
            if not same_request:
                raise ValidationError(
                    {"idempotency_key": "This key was already used for a different payment."}
                )
            return existing, False

    if invoice.status == Invoice.Status.VOID:
        raise ValidationError({"invoice": "A void invoice cannot receive payments."})
    if amount <= 0:
        raise ValidationError({"amount": "Payment amount must be greater than zero."})

    paid_amount = _invoice_net_paid(invoice)
    remaining = invoice.total_amount - paid_amount
    if amount > remaining:
        raise ValidationError(
            {"amount": f"Payment exceeds the remaining balance of {remaining:.2f}."}
        )

    payment = Payment.objects.create(
        invoice=invoice,
        idempotency_key=idempotency_key,
        amount=amount,
        method=method,
        reference=reference,
        recorded_by=user,
    )
    _update_invoice_payment_status(invoice)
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
    return payment, True


@transaction.atomic
def void_invoice(*, organization, invoice_id, reason, user):
    """Void an unpaid invoice; invoice records are never deleted."""
    invoice = Invoice.objects.select_for_update().get(pk=invoice_id, organization=organization)
    reason = reason.strip()
    if not reason:
        raise ValidationError({"reason": "A reason is required to void an invoice."})
    if invoice.status == Invoice.Status.VOID:
        return invoice, False
    if invoice.payments.exists():
        raise ValidationError({"invoice": "An invoice with recorded payments cannot be voided; record refunds instead."})
    if invoice.status != Invoice.Status.ISSUED:
        raise ValidationError({"status": "Only unpaid issued invoices can be voided."})

    invoice.status = Invoice.Status.VOID
    invoice.void_reason = reason
    invoice.voided_at = timezone.now()
    invoice.voided_by = user
    invoice.save(update_fields=["status", "void_reason", "voided_at", "voided_by"])
    record_event(
        organization=organization,
        action="invoice.voided",
        entity_type="invoice",
        entity_id=invoice.pk,
        summary=f"Invoice {invoice.invoice_number} was voided.",
        actor=user,
        metadata={"reason": reason},
    )
    return invoice, True


@transaction.atomic
def record_refund(*, organization, invoice_id, payment_id, amount, reason,
                  reference="", idempotency_key, user):
    """Record a partial/full refund with per-invoice idempotency and payment limits."""
    invoice = Invoice.objects.select_for_update().get(pk=invoice_id, organization=organization)
    reason = reason.strip()
    if not reason:
        raise ValidationError({"reason": "A reason is required to record a refund."})
    existing = Refund.objects.filter(invoice=invoice, idempotency_key=idempotency_key).first()
    if existing:
        same_request = (
            existing.payment_id == payment_id
            and existing.amount == amount
            and existing.reason == reason
            and existing.reference == reference
        )
        if not same_request:
            raise ValidationError({"idempotency_key": "This key was already used for a different refund."})
        return existing, False
    if invoice.status == Invoice.Status.VOID:
        raise ValidationError({"invoice": "A void invoice cannot be refunded."})
    try:
        payment = Payment.objects.get(pk=payment_id, invoice=invoice)
    except Payment.DoesNotExist as exc:
        raise ValidationError({"payment_id": "Payment does not belong to this invoice."}) from exc
    if amount <= 0:
        raise ValidationError({"amount": "Refund amount must be greater than zero."})

    already_refunded = payment.refunds.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    refundable = payment.amount - already_refunded
    if amount > refundable:
        raise ValidationError({"amount": f"Refund exceeds the refundable payment balance of {refundable:.2f}."})

    refund = Refund.objects.create(
        invoice=invoice,
        payment=payment,
        idempotency_key=idempotency_key,
        amount=amount,
        reason=reason,
        reference=reference,
        recorded_by=user,
    )
    _update_invoice_payment_status(invoice)
    record_event(
        organization=organization,
        action="payment.refunded",
        entity_type="invoice",
        entity_id=invoice.pk,
        summary=f"Refund recorded for invoice {invoice.invoice_number}.",
        actor=user,
        metadata={"refund_id": refund.pk, "payment_id": payment.pk,
                  "amount": str(amount), "invoice_status": invoice.status},
    )
    return refund, True


@transaction.atomic
def issue_supplier_bill(*, organization, purchase_order_id, supplier_invoice_number,
                        due_date=None, user):
    purchase_order = PurchaseOrder.objects.select_for_update().filter(
        pk=purchase_order_id,
        organization=organization,
    ).first()
    if purchase_order is None:
        raise PurchaseOrder.DoesNotExist
    supplier_invoice_number = supplier_invoice_number.strip()
    if not supplier_invoice_number:
        raise ValidationError({"supplier_invoice_number": "Supplier invoice number is required."})
    existing = SupplierBill.objects.filter(purchase_order=purchase_order).first()
    if existing:
        if existing.supplier_invoice_number != supplier_invoice_number or existing.due_date != due_date:
            raise ValidationError(
                {"purchase_order": "This purchase order already has a different supplier bill."}
            )
        return existing, False
    if purchase_order.status not in {
        PurchaseOrder.Status.RECEIVED,
        PurchaseOrder.Status.CANCELLED,
    }:
        raise ValidationError(
            {"purchase_order": "A supplier bill requires a fully received or cancelled purchase order."}
        )

    supplier = Supplier.objects.select_for_update().get(
        pk=purchase_order.supplier_id,
        organization=organization,
    )
    if SupplierBill.objects.filter(
        organization=organization,
        supplier=supplier,
        supplier_invoice_number=supplier_invoice_number,
    ).exists():
        raise ValidationError(
            {"supplier_invoice_number": "This supplier invoice number is already recorded."}
        )

    order_items = list(
        PurchaseOrderItem.objects.select_for_update()
        .filter(purchase_order=purchase_order, quantity_received__gt=0)
        .order_by("pk")
    )
    if not order_items:
        raise ValidationError({"items": "A supplier bill needs at least one received item."})
    total_amount = sum(
        (item.quantity_received * item.unit_cost for item in order_items),
        start=Decimal("0.00"),
    )
    if total_amount <= 0:
        raise ValidationError({"total_amount": "Supplier bill total must be greater than zero."})

    bill = SupplierBill.objects.create(
        organization=organization,
        purchase_order=purchase_order,
        supplier=supplier,
        supplier_invoice_number=supplier_invoice_number,
        total_amount=total_amount,
        due_date=due_date,
        created_by=user,
    )
    SupplierBillItem.objects.bulk_create(
        [
            SupplierBillItem(
                supplier_bill=bill,
                purchase_order_item=item,
                product_name=item.product_name,
                product_sku=item.product_sku,
                quantity=item.quantity_received,
                unit_cost=item.unit_cost,
            )
            for item in order_items
        ]
    )
    record_event(
        organization=organization,
        action="supplier_bill.issued",
        entity_type="supplier_bill",
        entity_id=bill.pk,
        summary=f"Supplier bill {bill.supplier_invoice_number} was recorded.",
        actor=user,
        metadata={
            "purchase_order_id": purchase_order.pk,
            "supplier_id": supplier.pk,
            "total_amount": str(total_amount),
        },
    )
    return bill, True


@transaction.atomic
def record_supplier_payment(*, organization, bill_id, amount, method,
                            reference="", idempotency_key, user):
    bill = SupplierBill.objects.select_for_update().filter(
        pk=bill_id,
        organization=organization,
    ).first()
    if bill is None:
        raise SupplierBill.DoesNotExist
    existing = SupplierPayment.objects.filter(
        bill=bill,
        idempotency_key=idempotency_key,
    ).first()
    if existing:
        same_request = (
            existing.amount == amount
            and existing.method == method
            and existing.reference == reference
        )
        if not same_request:
            raise ValidationError(
                {"idempotency_key": "This key was already used for a different supplier payment."}
            )
        return existing, False
    if amount <= 0:
        raise ValidationError({"amount": "Payment amount must be greater than zero."})

    paid_amount = bill.payments.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    remaining = bill.total_amount - paid_amount
    if amount > remaining:
        raise ValidationError(
            {"amount": f"Payment exceeds the remaining payable balance of {remaining:.2f}."}
        )
    payment = SupplierPayment.objects.create(
        bill=bill,
        idempotency_key=idempotency_key,
        amount=amount,
        method=method,
        reference=reference,
        recorded_by=user,
    )
    paid_amount += amount
    bill.status = (
        SupplierBill.Status.PAID
        if paid_amount == bill.total_amount
        else SupplierBill.Status.PARTIALLY_PAID
    )
    bill.save(update_fields=["status"])
    record_event(
        organization=organization,
        action="supplier_payment.recorded",
        entity_type="supplier_bill",
        entity_id=bill.pk,
        summary=f"Payment recorded for supplier bill {bill.supplier_invoice_number}.",
        actor=user,
        metadata={
            "supplier_payment_id": payment.pk,
            "amount": str(amount),
            "method": method,
            "bill_status": bill.status,
        },
    )
    return payment, True
