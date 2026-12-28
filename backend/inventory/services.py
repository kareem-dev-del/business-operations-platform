from django.core.exceptions import ValidationError
from django.db import transaction

from audit.services import record_event
from crm.models import Product

from .models import StockBalance, StockMovement


@transaction.atomic
def receive_stock(*, organization, product_id, quantity, reason, reference="", user=None):
    if quantity <= 0:
        raise ValidationError({"quantity": "Quantity must be greater than zero."})

    if not reason or not reason.strip():
        raise ValidationError({"reason": "A reason is required for stock receipt."})

    # Lock the product first so concurrent first-time receipts serialize too,
    # including when the StockBalance row has not been created yet.
    product = Product.objects.select_for_update().get(
        pk=product_id,
        organization=organization,
    )

    balance, _ = StockBalance.objects.get_or_create(
        organization=organization,
        product=product,
    )
    balance.quantity_on_hand += quantity
    balance.save(update_fields=["quantity_on_hand", "updated_at"])

    movement = StockMovement.objects.create(
        organization=organization,
        product=product,
        movement_type=StockMovement.MovementType.RECEIPT,
        quantity_change=quantity,
        reason=reason.strip(),
        reference=reference.strip(),
        created_by=user,
    )

    record_event(
        organization=organization,
        action="stock.received",
        entity_type="product",
        entity_id=product.pk,
        summary=f"Received {quantity} units for product {product.sku}.",
        actor=user,
        metadata={"quantity": quantity, "reference": reference.strip(), "movement_id": movement.pk},
    )
    return balance, movement
