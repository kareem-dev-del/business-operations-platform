from decimal import Decimal

from rest_framework import serializers

from sales.models import SalesOrder


class OverviewReportSerializer(serializers.Serializer):
    customers_count = serializers.IntegerField()
    active_products_count = serializers.IntegerField()
    sales_orders_by_status = serializers.DictField(child=serializers.IntegerField())
    invoices_count = serializers.IntegerField()
    invoiced_total = serializers.DecimalField(max_digits=14, decimal_places=2)
    payments_received = serializers.DecimalField(max_digits=14, decimal_places=2)
    refunds_issued = serializers.DecimalField(max_digits=14, decimal_places=2)
    outstanding_balance = serializers.DecimalField(max_digits=14, decimal_places=2)
    supplier_bills_count = serializers.IntegerField()
    supplier_bills_total = serializers.DecimalField(max_digits=14, decimal_places=2)
    supplier_payments_made = serializers.DecimalField(max_digits=14, decimal_places=2)
    accounts_payable = serializers.DecimalField(max_digits=14, decimal_places=2)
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


class SalesPerformanceQuerySerializer(serializers.Serializer):
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    status = serializers.ChoiceField(choices=SalesOrder.Status.choices, required=False)

    def validate(self, attrs):
        if attrs["start_date"] > attrs["end_date"]:
            raise serializers.ValidationError({"end_date": "End date must be on or after start date."})
        return attrs


class SalesPerformanceStatusSerializer(serializers.Serializer):
    order_count = serializers.IntegerField()
    sales_value = serializers.DecimalField(max_digits=14, decimal_places=2)


class SalesPerformanceReportSerializer(serializers.Serializer):
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    total_orders = serializers.IntegerField()
    sales_value = serializers.DecimalField(max_digits=14, decimal_places=2)
    average_order_value = serializers.DecimalField(max_digits=14, decimal_places=2)
    orders_by_status = serializers.DictField(child=SalesPerformanceStatusSerializer())
