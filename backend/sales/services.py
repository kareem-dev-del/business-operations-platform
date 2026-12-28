from django.core.exceptions import ValidationError
from django.db import transaction

from audit.services import record_event

from inventory.models import StockBalance, StockMovement, StockReservation

from .models import SalesOrder, SalesOrderItem


def _get_order_items(order):
    return list(
        SalesOrderItem.objects.select_for_update()
        .filter(order=order)
        .select_related("product")
        .order_by("product_id")
    )


def _get_locked_balances(product_ids):
    return {
        balance.product_id: balance
        for balance in StockBalance.objects.select_for_update()
        .filter(product_id__in=product_ids)
        .order_by("product_id")
    }


@transaction.atomic
def confirm_sales_order(*, organization, order_id, user=None):
    order = SalesOrder.objects.select_for_update().get(pk=order_id, organization=organization)

    if order.status != SalesOrder.Status.DRAFT:
        raise ValidationError({"status": "Only draft orders can be confirmed."})

    items = _get_order_items(order)
    if not items:
        raise ValidationError({"items": "An order must contain at least one item."})

    balances = {}
    for item in items:
        balance = (
            StockBalance.objects.select_for_update()
            .filter(product_id=item.product_id)
            .first()
        )
        if balance is None:
            raise ValidationError(
                {"items": f"No stock balance exists for product {item.product.sku}."}
            )
        if balance.quantity_available < item.quantity:
            raise ValidationError(
                {
                    "items": (
                        f"Insufficient available stock for {item.product.sku}: "
                        f"{balance.quantity_available} available, {item.quantity} requested."
                    )
                }
            )
        if StockReservation.objects.filter(order_item=item).exists():
            raise ValidationError(
                {"items": f"A reservation already exists for {item.product.sku}."}
            )
        balances[item.pk] = balance

    for item in items:
        balance = balances[item.pk]
        balance.quantity_reserved += item.quantity
        balance.save(update_fields=["quantity_reserved", "updated_at"])
        StockReservation.objects.create(
            order_item=item,
            quantity=item.quantity,
            status=StockReservation.Status.ACTIVE,
        )

    order.status = SalesOrder.Status.CONFIRMED
    order.save(update_fields=["status", "updated_at"])
    record_event(
        organization=organization,
        action="sales_order.confirmed",
        entity_type="sales_order",
        entity_id=order.pk,
        summary=f"Sales order {order.pk} was confirmed and stock reserved.",
        actor=user,
        metadata={"status": order.status},
    )
    return order


@transaction.atomic
def cancel_sales_order(*, organization, order_id, user=None):
    order = SalesOrder.objects.select_for_update().get(pk=order_id, organization=organization)

    if order.status == SalesOrder.Status.DRAFT:
        order.status = SalesOrder.Status.CANCELLED
        order.save(update_fields=["status", "updated_at"])
        record_event(
            organization=organization,
            action="sales_order.cancelled",
            entity_type="sales_order",
            entity_id=order.pk,
            summary=f"Draft sales order {order.pk} was cancelled.",
            actor=user,
            metadata={"previous_status": SalesOrder.Status.DRAFT, "status": order.status},
        )
        return order

    if order.status != SalesOrder.Status.CONFIRMED:
        raise ValidationError(
            {"status": "Only draft or confirmed orders can be cancelled."}
        )

    reservations = list(
        StockReservation.objects.select_for_update()
        .filter(order_item__order=order, status=StockReservation.Status.ACTIVE)
        .select_related("order_item")
        .order_by("order_item__product_id")
    )
    items_count = SalesOrderItem.objects.filter(order=order).count()
    if not reservations or len(reservations) != items_count:
        raise ValidationError(
            {"reservations": "The confirmed order does not have all active reservations."}
        )

    product_ids = [reservation.order_item.product_id for reservation in reservations]
    balances = _get_locked_balances(product_ids)
    if len(balances) != len(set(product_ids)):
        raise ValidationError({"reservations": "A stock balance is missing."})

    for reservation in reservations:
        balance = balances[reservation.order_item.product_id]
        if balance.quantity_reserved < reservation.quantity:
            raise ValidationError(
                {"reservations": "Reserved stock is lower than the reservation record."}
            )
        balance.quantity_reserved -= reservation.quantity
        balance.save(update_fields=["quantity_reserved", "updated_at"])
        reservation.status = StockReservation.Status.RELEASED
        reservation.save(update_fields=["status", "updated_at"])

    order.status = SalesOrder.Status.CANCELLED
    order.save(update_fields=["status", "updated_at"])
    record_event(
        organization=organization,
        action="sales_order.cancelled",
        entity_type="sales_order",
        entity_id=order.pk,
        summary=f"Confirmed sales order {order.pk} was cancelled and reservations released.",
        actor=user,
        metadata={"previous_status": SalesOrder.Status.CONFIRMED, "status": order.status},
    )
    return order


@transaction.atomic
def fulfill_sales_order(*, organization, order_id, user=None):
    order = SalesOrder.objects.select_for_update().get(pk=order_id, organization=organization)
    if order.status != SalesOrder.Status.CONFIRMED:
        raise ValidationError({"status": "Only confirmed orders can be fulfilled."})

    items = _get_order_items(order)
    reservations = list(
        StockReservation.objects.select_for_update()
        .filter(order_item__order=order, status=StockReservation.Status.ACTIVE)
        .select_related("order_item")
        .order_by("order_item__product_id")
    )
    if not items or len(reservations) != len(items):
        raise ValidationError(
            {"reservations": "The confirmed order does not have all active reservations."}
        )

    product_ids = [reservation.order_item.product_id for reservation in reservations]
    balances = _get_locked_balances(product_ids)
    if len(balances) != len(set(product_ids)):
        raise ValidationError({"reservations": "A stock balance is missing."})

    for reservation in reservations:
        item = reservation.order_item
        balance = balances[item.product_id]
        if balance.quantity_reserved < reservation.quantity:
            raise ValidationError(
                {"reservations": "Reserved stock is lower than the reservation record."}
            )
        if balance.quantity_on_hand < reservation.quantity:
            raise ValidationError(
                {"stock": f"Insufficient physical stock for {item.product.sku}."}
            )

    for reservation in reservations:
        item = reservation.order_item
        balance = balances[item.product_id]
        balance.quantity_on_hand -= reservation.quantity
        balance.quantity_reserved -= reservation.quantity
        balance.save(update_fields=["quantity_on_hand", "quantity_reserved", "updated_at"])
        StockMovement.objects.create(
            organization=organization,
            product=item.product,
            movement_type=StockMovement.MovementType.DELIVERY,
            quantity_change=-reservation.quantity,
            reason=f"Sales order {order.pk} delivered",
            reference=f"SO-{order.pk}",
            created_by=user,
        )
        reservation.status = StockReservation.Status.FULFILLED
        reservation.save(update_fields=["status", "updated_at"])

    order.status = SalesOrder.Status.FULFILLED
    order.save(update_fields=["status", "updated_at"])
    record_event(
        organization=organization,
        action="sales_order.fulfilled",
        entity_type="sales_order",
        entity_id=order.pk,
        summary=f"Sales order {order.pk} was fulfilled and stock delivered.",
        actor=user,
        metadata={"status": order.status, "items_count": len(items)},
    )
    return order
