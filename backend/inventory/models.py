from django.conf import settings
from django.db import models

from crm.models import Product
from organizations.models import Organization


class StockBalance(models.Model):
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="stock_balances",
    )
    product = models.OneToOneField(
        Product,
        on_delete=models.PROTECT,
        related_name="stock_balance",
    )
    quantity_on_hand = models.PositiveIntegerField(default=0)
    quantity_reserved = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity_reserved__lte=models.F("quantity_on_hand")),
                name="stock_reserved_lte_on_hand",
            ),
        ]

    @property
    def quantity_available(self):
        return self.quantity_on_hand - self.quantity_reserved

    def __str__(self):
        return f"{self.product.sku}: {self.quantity_available} available"


class StockMovement(models.Model):
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="stock_movements",
    )
    class MovementType(models.TextChoices):
        RECEIPT = "receipt", "Receipt"
        DELIVERY = "delivery", "Delivery"
        ADJUSTMENT = "adjustment", "Adjustment"

    product = models.ForeignKey(
        Product,
        on_delete=models.PROTECT,
        related_name="stock_movements",
    )
    movement_type = models.CharField(max_length=20, choices=MovementType.choices)
    quantity_change = models.IntegerField(
        help_text="Signed quantity change: positive adds stock; negative removes stock."
    )
    reason = models.CharField(max_length=255)
    reference = models.CharField(max_length=100, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="stock_movements",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(quantity_change=0),
                name="stock_movement_nonzero_quantity",
            ),
        ]
        indexes = [
            models.Index(fields=["product", "created_at"], name="stock_prod_created_idx"),
        ]

    def __str__(self):
        return f"{self.product.sku}: {self.quantity_change:+d}"


class StockReservation(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        RELEASED = "released", "Released"
        FULFILLED = "fulfilled", "Fulfilled"

    order_item = models.OneToOneField(
        "sales.SalesOrderItem",
        on_delete=models.PROTECT,
        related_name="stock_reservation",
    )
    quantity = models.PositiveIntegerField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gt=0),
                name="stock_reservation_quantity_positive",
            ),
        ]

    def __str__(self):
        return f"Order item {self.order_item_id}: {self.quantity} ({self.status})"
