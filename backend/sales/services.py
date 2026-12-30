from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from audit.services import record_event

from inventory.models import StockBalance, StockMovement, StockReservation

from .models import Quotation, QuotationItem, SalesOrder, SalesOrderItem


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

    if order.status == SalesOrder.Status.CONFIRMED:
        return order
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

    if order.status == SalesOrder.Status.CANCELLED:
        return order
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
    if order.status == SalesOrder.Status.FULFILLED:
        return order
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


def _locked_quotation(*, organization, quotation_id):
    # Lock only the quotation row. converted_order is nullable, and PostgreSQL
    # rejects FOR UPDATE on the nullable side of the LEFT OUTER JOIN created by
    # select_related("converted_order").
    return Quotation.objects.select_for_update(of=("self",)).select_related(
        "customer", "converted_order"
    ).get(pk=quotation_id, organization=organization)


def _record_quotation_event(*, quotation, action, user, summary, metadata=None):
    record_event(
        organization=quotation.organization,
        action=action,
        entity_type="quotation",
        entity_id=quotation.pk,
        summary=summary,
        actor=user,
        metadata=metadata or {"status": quotation.status},
    )


@transaction.atomic
def send_quotation(*, organization, quotation_id, user=None):
    quotation = _locked_quotation(organization=organization, quotation_id=quotation_id)
    if quotation.status != Quotation.Status.DRAFT:
        raise ValidationError({"status": "Only draft quotations can be sent."})
    if quotation.valid_until and quotation.valid_until < timezone.localdate():
        raise ValidationError({"valid_until": "A quotation with a past expiry date cannot be sent."})

    quotation.status = Quotation.Status.SENT
    quotation.save(update_fields=["status", "updated_at"])
    _record_quotation_event(
        quotation=quotation,
        action="quotation.sent",
        user=user,
        summary=f"Quotation {quotation.pk} was sent to the customer.",
    )
    return quotation


@transaction.atomic
def accept_quotation(*, organization, quotation_id, user=None):
    quotation = _locked_quotation(organization=organization, quotation_id=quotation_id)
    if quotation.status != Quotation.Status.SENT:
        raise ValidationError({"status": "Only sent quotations can be accepted."})
    if quotation.valid_until and quotation.valid_until < timezone.localdate():
        raise ValidationError({"valid_until": "This quotation has expired and cannot be accepted."})

    quotation.status = Quotation.Status.ACCEPTED
    quotation.save(update_fields=["status", "updated_at"])
    _record_quotation_event(
        quotation=quotation,
        action="quotation.accepted",
        user=user,
        summary=f"Quotation {quotation.pk} was accepted by the customer.",
    )
    return quotation


@transaction.atomic
def reject_quotation(*, organization, quotation_id, user=None):
    quotation = _locked_quotation(organization=organization, quotation_id=quotation_id)
    if quotation.status != Quotation.Status.SENT:
        raise ValidationError({"status": "Only sent quotations can be rejected."})

    quotation.status = Quotation.Status.REJECTED
    quotation.save(update_fields=["status", "updated_at"])
    _record_quotation_event(
        quotation=quotation,
        action="quotation.rejected",
        user=user,
        summary=f"Quotation {quotation.pk} was rejected by the customer.",
    )
    return quotation


@transaction.atomic
def expire_quotation(*, organization, quotation_id, user=None):
    quotation = _locked_quotation(organization=organization, quotation_id=quotation_id)
    if quotation.status != Quotation.Status.SENT:
        raise ValidationError({"status": "Only sent quotations can expire."})
    if not quotation.valid_until or quotation.valid_until >= timezone.localdate():
        raise ValidationError({"valid_until": "The quotation expiry date has not passed."})

    quotation.status = Quotation.Status.EXPIRED
    quotation.save(update_fields=["status", "updated_at"])
    _record_quotation_event(
        quotation=quotation,
        action="quotation.expired",
        user=user,
        summary=f"Quotation {quotation.pk} expired without an accepted response.",
    )
    return quotation


@transaction.atomic
def convert_quotation_to_order(*, organization, quotation_id, user=None):
    quotation = _locked_quotation(organization=organization, quotation_id=quotation_id)
    if quotation.status == Quotation.Status.CONVERTED:
        return quotation, quotation.converted_order, False
    if quotation.status != Quotation.Status.ACCEPTED:
        raise ValidationError({"status": "Only accepted quotations can be converted to orders."})

    items = list(
        QuotationItem.objects.select_for_update()
        .filter(quotation=quotation)
        .order_by("product_id")
    )
    if not items:
        raise ValidationError({"items": "A quotation needs at least one item to be converted."})

    order = SalesOrder.objects.create(
        organization=organization,
        customer=quotation.customer,
        status=SalesOrder.Status.DRAFT,
    )
    SalesOrderItem.objects.bulk_create(
        [
            SalesOrderItem(
                order=order,
                product=item.product,
                product_name=item.product_name,
                product_sku=item.product_sku,
                quantity=item.quantity,
                unit_price=item.unit_price,
            )
            for item in items
        ]
    )
    quotation.status = Quotation.Status.CONVERTED
    quotation.converted_order = order
    quotation.save(update_fields=["status", "converted_order", "updated_at"])
    _record_quotation_event(
        quotation=quotation,
        action="quotation.converted",
        user=user,
        summary=f"Quotation {quotation.pk} was converted to sales order {order.pk}.",
        metadata={"status": quotation.status, "sales_order_id": order.pk},
    )
    record_event(
        organization=organization,
        action="sales_order.created_from_quotation",
        entity_type="sales_order",
        entity_id=order.pk,
        summary=f"Sales order {order.pk} was created from quotation {quotation.pk}.",
        actor=user,
        metadata={"quotation_id": quotation.pk, "customer_id": order.customer_id},
    )
    return quotation, order, True


@transaction.atomic
def update_draft_quotation(*, organization, quotation_id, user, **changes):
    quotation = _locked_quotation(organization=organization, quotation_id=quotation_id)
    if quotation.status != Quotation.Status.DRAFT:
        raise ValidationError({"status": "Only draft quotations can be edited."})

    updated_fields = ["updated_at"]
    if "customer_id" in changes:
        quotation.customer = changes["customer_id"]
        updated_fields.append("customer")
    if "valid_until" in changes:
        quotation.valid_until = changes["valid_until"]
        updated_fields.append("valid_until")

    items_updated = "items" in changes
    if items_updated:
        items = changes["items"]
        quotation.items.all().delete()
        QuotationItem.objects.bulk_create(
            [
                QuotationItem(
                    quotation=quotation,
                    product=item["product_id"],
                    product_name=item["product_id"].name,
                    product_sku=item["product_id"].sku,
                    quantity=item["quantity"],
                    unit_price=item["product_id"].price,
                )
                for item in items
            ]
        )

    quotation.save(update_fields=updated_fields)
    _record_quotation_event(
        quotation=quotation,
        action="quotation.updated",
        user=user,
        summary=f"Draft quotation {quotation.pk} was updated.",
        metadata={"items_replaced": items_updated},
    )
    return quotation
