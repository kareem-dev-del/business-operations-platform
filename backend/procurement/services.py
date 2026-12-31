from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from audit.services import record_event
from crm.models import Product
from inventory.services import receive_stock

from .models import (
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseReceipt,
    PurchaseReceiptItem,
    Supplier,
)


@transaction.atomic
def create_purchase_order(*, organization, supplier_id, items, user,
                          expected_delivery_date=None, notes=""):
    supplier = Supplier.objects.select_for_update().filter(
        pk=supplier_id,
        organization=organization,
        is_active=True,
    ).first()
    if supplier is None:
        raise ValidationError({"supplier_id": "Select an active supplier in this company."})
    if not items:
        raise ValidationError({"items": "A purchase order needs at least one item."})

    product_ids = [item["product"].pk for item in items]
    if len(product_ids) != len(set(product_ids)):
        raise ValidationError({"items": "A product can appear only once in a purchase order."})
    products = Product.objects.select_for_update().filter(
        pk__in=product_ids,
        organization=organization,
        is_active=True,
    ).in_bulk()
    if set(products) != set(product_ids):
        raise ValidationError({"items": "Every product must be active and belong to this company."})
    items = [{**item, "product": products[item["product"].pk]} for item in items]

    purchase_order = PurchaseOrder.objects.create(
        organization=organization,
        supplier=supplier,
        order_number=f"PO-{uuid4().hex[:12].upper()}",
        expected_delivery_date=expected_delivery_date,
        notes=notes.strip(),
        created_by=user,
    )
    PurchaseOrderItem.objects.bulk_create(
        [
            PurchaseOrderItem(
                purchase_order=purchase_order,
                product=item["product"],
                product_name=item["product"].name,
                product_sku=item["product"].sku,
                quantity_ordered=item["quantity"],
                unit_cost=item["unit_cost"],
            )
            for item in items
        ]
    )
    record_event(
        organization=organization,
        action="purchase_order.created",
        entity_type="purchase_order",
        entity_id=purchase_order.pk,
        summary=f"Purchase order {purchase_order.order_number} was created.",
        actor=user,
        metadata={"supplier_id": supplier.pk, "items_count": len(items)},
    )
    return purchase_order


@transaction.atomic
def submit_purchase_order(*, organization, purchase_order_id, user):
    purchase_order = PurchaseOrder.objects.select_for_update().filter(
        pk=purchase_order_id,
        organization=organization,
    ).first()
    if purchase_order is None:
        raise PurchaseOrder.DoesNotExist
    if purchase_order.status in {
        PurchaseOrder.Status.ORDERED,
        PurchaseOrder.Status.PARTIALLY_RECEIVED,
        PurchaseOrder.Status.RECEIVED,
    }:
        return purchase_order, False
    if purchase_order.status != PurchaseOrder.Status.DRAFT:
        raise ValidationError({"status": "A cancelled purchase order cannot be submitted."})
    if not purchase_order.items.exists():
        raise ValidationError({"items": "An empty purchase order cannot be submitted."})

    purchase_order.status = PurchaseOrder.Status.ORDERED
    purchase_order.save(update_fields=["status", "updated_at"])
    record_event(
        organization=organization,
        action="purchase_order.submitted",
        entity_type="purchase_order",
        entity_id=purchase_order.pk,
        summary=f"Purchase order {purchase_order.order_number} was submitted to its supplier.",
        actor=user,
    )
    return purchase_order, True


@transaction.atomic
def receive_purchase_order(*, organization, purchase_order_id, items,
                           idempotency_key, reference="", user):
    purchase_order = PurchaseOrder.objects.select_for_update().filter(
        pk=purchase_order_id,
        organization=organization,
    ).first()
    if purchase_order is None:
        raise PurchaseOrder.DoesNotExist

    requested = {item["purchase_order_item_id"]: item["quantity"] for item in items}
    if not requested or len(requested) != len(items):
        raise ValidationError({"items": "Provide one or more distinct purchase order items."})

    existing = PurchaseReceipt.objects.filter(
        purchase_order=purchase_order,
        idempotency_key=idempotency_key,
    ).first()
    if existing:
        existing_items = dict(
            existing.items.values_list("purchase_order_item_id", "quantity")
        )
        if existing_items != requested or existing.reference != reference.strip():
            raise ValidationError({"idempotency_key": "This key was already used for a different receipt."})
        return existing, False

    if purchase_order.status not in {
        PurchaseOrder.Status.ORDERED,
        PurchaseOrder.Status.PARTIALLY_RECEIVED,
    }:
        raise ValidationError({"status": "Only an ordered, not-yet-complete purchase order can be received."})

    order_items = {
        item.pk: item
        for item in PurchaseOrderItem.objects.select_for_update()
        .filter(purchase_order=purchase_order, pk__in=requested)
        .select_related("product")
        .order_by("pk")
    }
    if set(order_items) != set(requested):
        raise ValidationError({"items": "Every received item must belong to this purchase order."})
    for item_id, quantity in requested.items():
        if quantity <= 0:
            raise ValidationError({"items": "Received quantities must be greater than zero."})
        order_item = order_items[item_id]
        if quantity > order_item.quantity_remaining:
            raise ValidationError(
                {"items": f"Receipt exceeds the remaining quantity for {order_item.product_sku}."}
            )

    receipt = PurchaseReceipt.objects.create(
        purchase_order=purchase_order,
        idempotency_key=idempotency_key,
        reference=reference.strip(),
        received_by=user,
    )
    for item_id, quantity in requested.items():
        order_item = order_items[item_id]
        PurchaseReceiptItem.objects.create(
            receipt=receipt,
            purchase_order_item=order_item,
            quantity=quantity,
        )
        order_item.quantity_received += quantity
        order_item.save(update_fields=["quantity_received"])
        receive_stock(
            organization=organization,
            product_id=order_item.product_id,
            quantity=quantity,
            reason=f"Purchase order {purchase_order.order_number} receipt",
            reference=reference.strip() or purchase_order.order_number,
            user=user,
        )

    all_received = not PurchaseOrderItem.objects.filter(
        purchase_order=purchase_order,
        quantity_received__lt=F("quantity_ordered"),
    ).exists()
    purchase_order.status = (
        PurchaseOrder.Status.RECEIVED
        if all_received
        else PurchaseOrder.Status.PARTIALLY_RECEIVED
    )
    purchase_order.save(update_fields=["status", "updated_at"])
    record_event(
        organization=organization,
        action="purchase_order.received",
        entity_type="purchase_order",
        entity_id=purchase_order.pk,
        summary=f"Receipt recorded for purchase order {purchase_order.order_number}.",
        actor=user,
        metadata={
            "receipt_id": receipt.pk,
            "quantities": {str(item_id): quantity for item_id, quantity in requested.items()},
            "status": purchase_order.status,
        },
    )
    return receipt, True


@transaction.atomic
def cancel_purchase_order(*, organization, purchase_order_id, reason, user):
    purchase_order = PurchaseOrder.objects.select_for_update().filter(
        pk=purchase_order_id,
        organization=organization,
    ).first()
    if purchase_order is None:
        raise PurchaseOrder.DoesNotExist
    reason = reason.strip()
    if not reason:
        raise ValidationError({"reason": "A cancellation reason is required."})
    if purchase_order.status == PurchaseOrder.Status.CANCELLED:
        return purchase_order, False
    if purchase_order.status == PurchaseOrder.Status.RECEIVED:
        raise ValidationError({"status": "A fully received purchase order cannot be cancelled."})

    purchase_order.status = PurchaseOrder.Status.CANCELLED
    purchase_order.cancellation_reason = reason
    purchase_order.cancelled_at = timezone.now()
    purchase_order.cancelled_by = user
    purchase_order.save(
        update_fields=["status", "cancellation_reason", "cancelled_at", "cancelled_by", "updated_at"]
    )
    record_event(
        organization=organization,
        action="purchase_order.cancelled",
        entity_type="purchase_order",
        entity_id=purchase_order.pk,
        summary=f"Purchase order {purchase_order.order_number} was cancelled.",
        actor=user,
        metadata={"reason": reason},
    )
    return purchase_order, True
