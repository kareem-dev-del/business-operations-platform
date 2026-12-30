from rest_framework import serializers


class OverviewReportSerializer(serializers.Serializer):
    customers_count = serializers.IntegerField()
    active_products_count = serializers.IntegerField()
    sales_orders_by_status = serializers.DictField(child=serializers.IntegerField())
    invoices_count = serializers.IntegerField()
    invoiced_total = serializers.DecimalField(max_digits=14, decimal_places=2)
    payments_received = serializers.DecimalField(max_digits=14, decimal_places=2)
    refunds_issued = serializers.DecimalField(max_digits=14, decimal_places=2)
    outstanding_balance = serializers.DecimalField(max_digits=14, decimal_places=2)
    inventory_quantity_on_hand = serializers.IntegerField()
    inventory_quantity_reserved = serializers.IntegerField()
    inventory_quantity_available = serializers.IntegerField()
    tickets_by_status = serializers.DictField(child=serializers.IntegerField())


class LowStockQuerySerializer(serializers.Serializer):
    threshold = serializers.IntegerField(min_value=0, default=5)


class LowStockProductSerializer(serializers.Serializer):
    product_id = serializers.IntegerField()
    product_name = serializers.CharField()
    sku = serializers.CharField()
    quantity_on_hand = serializers.IntegerField()
    quantity_reserved = serializers.IntegerField()
    available = serializers.IntegerField()


class LowStockReportSerializer(serializers.Serializer):
    threshold = serializers.IntegerField()
    count = serializers.IntegerField()
    products = LowStockProductSerializer(many=True)
