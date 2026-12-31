from decimal import Decimal
from uuid import uuid4

from django.utils import timezone
from rest_framework.test import APITestCase

from billing.models import Invoice, Payment, SupplierBill, SupplierPayment
from billing.services import record_refund
from crm.models import Product
from helpdesk.models import Ticket
from inventory.models import StockBalance
from organizations.models import Organization
from procurement.models import PurchaseOrder, Supplier
from sales.models import SalesOrder

from testing_helpers import (
    make_customer,
    make_order,
    make_product,
    make_stock,
    make_user,
    make_user_in_organization,
)


class ReportsApiTests(APITestCase):
    def setUp(self):
        self.manager = make_user("manager_report_test", "manager")
        self.inventory_user = make_user("inventory_report_test", "inventory")
        self.customer = make_customer(phone="01088889999")
        low_product = make_product(name="Low stock", sku="REPORT-LOW")
        high_product = make_product(name="Healthy stock", sku="REPORT-HIGH")
        make_stock(low_product, on_hand=4, reserved=2)
        make_stock(high_product, on_hand=20, reserved=3)
        order = make_order(customer=self.customer, product=high_product, status=SalesOrder.Status.FULFILLED)
        invoice = Invoice.objects.create(
            organization=order.organization,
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
            organization=self.customer.organization,
            customer=self.customer,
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
        self.assertEqual(Decimal(str(response.data["refunds_issued"])), Decimal("0.00"))
        self.assertEqual(Decimal(str(response.data["outstanding_balance"])), Decimal("60.00"))
        self.assertEqual(response.data["inventory_quantity_available"], 19)

    def test_overview_subtracts_refunds_from_received_payments(self):
        invoice = Invoice.objects.get(invoice_number="INV-REPORT-1")
        payment = invoice.payments.get()
        record_refund(
            organization=invoice.organization,
            invoice_id=invoice.pk,
            payment_id=payment.pk,
            amount=Decimal("15.00"),
            reason="Returned item",
            idempotency_key=uuid4(),
            user=self.manager,
        )
        self.client.force_authenticate(self.manager)
        response = self.client.get("/api/v1/reports/overview/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Decimal(str(response.data["payments_received"])), Decimal("25.00"))
        self.assertEqual(Decimal(str(response.data["refunds_issued"])), Decimal("15.00"))
        self.assertEqual(Decimal(str(response.data["outstanding_balance"])), Decimal("75.00"))

    def test_overview_reports_supplier_bills_payments_and_accounts_payable(self):
        supplier = Supplier.objects.create(
            organization=self.customer.organization,
            name="Report Supplier",
        )
        order = PurchaseOrder.objects.create(
            organization=self.customer.organization,
            supplier=supplier,
            order_number="PO-REPORT-001",
            created_by=self.manager,
        )
        bill = SupplierBill.objects.create(
            organization=self.customer.organization,
            purchase_order=order,
            supplier=supplier,
            supplier_invoice_number="SUP-INV-001",
            status=SupplierBill.Status.PARTIALLY_PAID,
            total_amount=Decimal("80.00"),
            created_by=self.manager,
        )
        SupplierPayment.objects.create(
            bill=bill,
            idempotency_key=uuid4(),
            amount=Decimal("25.00"),
            method=Payment.Method.BANK_TRANSFER,
            recorded_by=self.manager,
        )
        self.client.force_authenticate(self.manager)

        response = self.client.get("/api/v1/reports/overview/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["supplier_bills_count"], 1)
        self.assertEqual(Decimal(str(response.data["supplier_bills_total"])), Decimal("80.00"))
        self.assertEqual(Decimal(str(response.data["supplier_payments_made"])), Decimal("25.00"))
        self.assertEqual(Decimal(str(response.data["accounts_payable"])), Decimal("55.00"))

    def test_low_stock_threshold_is_applied_to_available_quantity(self):
        self.client.force_authenticate(self.inventory_user)
        response = self.client.get("/api/v1/reports/inventory/low-stock/?threshold=2")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["products"][0]["sku"], "REPORT-LOW")
        self.assertEqual(response.data["products"][0]["available"], 2)

    def test_sales_report_summarizes_snapshot_values_by_status_for_inclusive_dates(self):
        product = Product.objects.get(sku="REPORT-HIGH")
        make_order(
            customer=self.customer,
            product=product,
            quantity=2,
            status=SalesOrder.Status.CONFIRMED,
        )
        today = timezone.localdate().isoformat()
        sales_user = make_user("sales_performance_report", "sales")
        self.client.force_authenticate(sales_user)

        response = self.client.get(
            f"/api/v1/reports/sales/performance/?start_date={today}&end_date={today}"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["total_orders"], 2)
        self.assertEqual(Decimal(str(response.data["sales_value"])), Decimal("75.00"))
        self.assertEqual(Decimal(str(response.data["average_order_value"])), Decimal("37.50"))
        self.assertEqual(response.data["orders_by_status"][SalesOrder.Status.FULFILLED]["order_count"], 1)
        self.assertEqual(response.data["orders_by_status"][SalesOrder.Status.CONFIRMED]["order_count"], 1)

        filtered = self.client.get(
            f"/api/v1/reports/sales/performance/?start_date={today}&end_date={today}"
            f"&status={SalesOrder.Status.FULFILLED}"
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.data["total_orders"], 1)
        self.assertEqual(Decimal(str(filtered.data["sales_value"])), Decimal("25.00"))

    def test_sales_report_rejects_invalid_date_range_and_denies_inventory_role(self):
        sales_user = make_user("sales_performance_validation", "sales")
        self.client.force_authenticate(sales_user)
        invalid = self.client.get(
            "/api/v1/reports/sales/performance/?start_date=2026-12-31&end_date=2026-12-01"
        )
        self.assertEqual(invalid.status_code, 400)

        self.client.force_authenticate(self.inventory_user)
        denied = self.client.get(
            "/api/v1/reports/sales/performance/?start_date=2026-12-01&end_date=2026-12-31"
        )
        self.assertEqual(denied.status_code, 403)

    def test_sales_report_is_scoped_to_the_active_company(self):
        other_organization = Organization.objects.create(
            name="Sales Report Isolated Company",
            slug="sales-report-isolated-company",
        )
        other_sales_user = make_user_in_organization(
            "isolated_sales_report_user", "sales", other_organization
        )
        self.client.force_authenticate(other_sales_user)
        today = timezone.localdate().isoformat()

        response = self.client.get(
            f"/api/v1/reports/sales/performance/?start_date={today}&end_date={today}"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["total_orders"], 0)
        self.assertEqual(Decimal(str(response.data["sales_value"])), Decimal("0.00"))

    def test_negative_low_stock_threshold_is_rejected(self):
        self.client.force_authenticate(self.inventory_user)
        response = self.client.get("/api/v1/reports/inventory/low-stock/?threshold=-1")
        self.assertEqual(response.status_code, 400)

    def test_sales_role_cannot_read_finance_overview(self):
        sales_user = make_user("sales_report_denied", "sales")
        self.client.force_authenticate(sales_user)
        response = self.client.get("/api/v1/reports/overview/")
        self.assertEqual(response.status_code, 403)

    def test_reports_do_not_include_another_companies_operations(self):
        other_organization = Organization.objects.create(
            name="Isolated Reports Company",
            slug="isolated-reports-company",
        )
        other_manager = make_user_in_organization(
            "isolated_reports_manager",
            "manager",
            other_organization,
        )
        self.client.force_authenticate(other_manager)

        response = self.client.get("/api/v1/reports/overview/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["customers_count"], 0)
        self.assertEqual(response.data["active_products_count"], 0)
        self.assertEqual(response.data["invoices_count"], 0)
        self.assertEqual(response.data["inventory_quantity_on_hand"], 0)
