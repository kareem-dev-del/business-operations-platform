from django.contrib import admin

from .models import StockBalance, StockMovement, StockReservation


@admin.register(StockBalance)
class StockBalanceAdmin(admin.ModelAdmin):
    list_display = (
        "product",
        "quantity_on_hand",
        "quantity_reserved",
        "quantity_available",
        "updated_at",
    )
    search_fields = ("product__name", "product__sku")
    readonly_fields = ("quantity_available", "updated_at")


@admin.register(StockMovement)
class StockMovementAdmin(admin.ModelAdmin):
    list_display = (
        "product",
        "movement_type",
        "quantity_change",
        "reference",
        "created_by",
        "created_at",
    )
    list_filter = ("movement_type", "created_at")
    search_fields = ("product__name", "product__sku", "reference", "reason")
    readonly_fields = (
        "product",
        "movement_type",
        "quantity_change",
        "reason",
        "reference",
        "created_by",
        "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(StockReservation)
class StockReservationAdmin(admin.ModelAdmin):
    list_display = ("order_item", "quantity", "status", "created_at", "updated_at")
    list_filter = ("status", "created_at")
    search_fields = (
        "order_item__order__id",
        "order_item__product__name",
        "order_item__product__sku",
    )
    readonly_fields = ("order_item", "quantity", "status", "created_at", "updated_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
