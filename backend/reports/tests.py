from decimal import Decimal

from rest_framework.test import APITestCase

from billing.models import Invoice, Payment
from crm.models import Product
from helpdesk.models import Ticket
from inventory.models import StockBalance
from sales.models import SalesOrder

from testing_helpers import make_customer, make_order, make_product, make_stock, make_user


class ReportsApiTests(APITestCase):
    def setUp(self):
        self.manager = make_user("manager_report_test", "manager")
        self.inventory_user = make_user("inventory_report_test", "inventory")
        customer = make_customer(phone="01088889999")
        low_product = make_product(name="Low stock", sku="REPORT-LOW")
        high_product = make_product(name="Healthy stock", sku="REPORT-HIGH")
        make_stock(low_product, on_hand=4, reserved=2)
        make_stock(high_product, on_hand=20, reserved=3)
        order = make_order(customer=customer, product=high_product, status=SalesOrder.Status.FULFILLED)
        invoice = Invoice.objects.create(
            order=order,
            invoice_number="INV-REPORT-1",
            status=Invoice.Status.PARTIALLY_PAID,
            total_amount=Decimal("100.00"),
        )
        Payment.objects.create(
            invoice=invoice,
            amount=Decimal("40.00"),
            method=Payment.Method.CASH,
            recorded_by=self.manager,
        )
        Ticket.objects.create(
            customer=customer,
            subject="Report ticket",
            description="Report setup ticket.",
            status=Ticket.Status.OPEN,
            created_by=self.manager,
        )

    def test_overview_reports_counts_and_separates_billed_from_paid(self):
        self.client.force_authenticate(self.manager)
        response = self.client.get("/api/v1/reports/overview/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["sales_orders_by_status"][SalesOrder.Status.FULFILLED], 1)
        self.assertEqual(response.data["tickets_by_status"][Ticket.Status.OPEN], 1)
        self.assertEqual(Decimal(str(response.data["invoiced_total"])), Decimal("100.00"))
        self.assertEqual(Decimal(str(response.data["payments_received"])), Decimal("40.00"))
        self.assertEqual(Decimal(str(response.data["outstanding_balance"])), Decimal("60.00"))
        self.assertEqual(response.data["inventory_quantity_available"], 19)

    def test_low_stock_threshold_is_applied_to_available_quantity(self):
        self.client.force_authenticate(self.inventory_user)
        response = self.client.get("/api/v1/reports/inventory/low-stock/?threshold=2")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["products"][0]["sku"], "REPORT-LOW")
        self.assertEqual(response.data["products"][0]["available"], 2)

    def test_negative_low_stock_threshold_is_rejected(self):
        self.client.force_authenticate(self.inventory_user)
        response = self.client.get("/api/v1/reports/inventory/low-stock/?threshold=-1")
        self.assertEqual(response.status_code, 400)

    def test_sales_role_cannot_read_finance_overview(self):
        sales_user = make_user("sales_report_denied", "sales")
        self.client.force_authenticate(sales_user)
        response = self.client.get("/api/v1/reports/overview/")
        self.assertEqual(response.status_code, 403)
