from decimal import Decimal
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.test import TestCase

from audit.models import AuditEvent
from billing.models import Invoice, Payment, Refund, SupplierBill
from billing.services import (
    issue_invoice,
    issue_supplier_bill,
    record_payment,
    record_refund,
    record_supplier_payment,
    void_invoice,
)
from organizations.models import Organization
from procurement.models import PurchaseOrder, PurchaseOrderItem, Supplier
from sales.models import SalesOrder

from testing_helpers import (
    make_customer,
    make_order,
    make_product,
    make_user,
    make_user_in_organization,
)


class InvoiceAndPaymentTests(TestCase):
    def setUp(self):
        self.finance_user = make_user("finance_test", "finance")
        self.customer = make_customer(phone="01055556666")
        self.product = make_product(sku="BILL-001", price="125.50")
        self.order = make_order(
            customer=self.customer,
            product=self.product,
            quantity=2,
            status=SalesOrder.Status.FULFILLED,
        )

    def test_issue_invoice_snapshots_items_and_total(self):
        invoice, created = issue_invoice(organization=self.order.organization, order_id=self.order.pk, user=self.finance_user)
        self.assertTrue(created)
        self.assertEqual(invoice.total_amount, Decimal("251.00"))
        self.assertEqual(invoice.status, Invoice.Status.ISSUED)
        item = invoice.items.get()
        self.assertEqual(item.product_name, self.product.name)
        self.assertEqual(item.product_sku, self.product.sku)
        self.assertEqual(item.line_total, Decimal("251.00"))
        self.assertTrue(AuditEvent.objects.filter(action="invoice.issued", actor=self.finance_user).exists())

    def test_invoice_uses_the_sales_order_item_name_and_sku_snapshot(self):
        self.product.name = "Renamed after the order"
        self.product.sku = "BILL-RENAMED"
        self.product.save(update_fields=["name", "sku", "updated_at"])

        invoice, created = issue_invoice(
            organization=self.order.organization,
            order_id=self.order.pk,
            user=self.finance_user,
        )
        self.assertTrue(created)

        item = invoice.items.get()
        self.assertEqual(item.product_name, "Test Product")
        self.assertEqual(item.product_sku, "BILL-001")

    def test_draft_order_cannot_be_invoiced_and_invoice_retry_returns_existing(self):
        draft = make_order(customer=self.customer, product=self.product, quantity=1)
        with self.assertRaises(ValidationError):
            issue_invoice(organization=draft.organization, order_id=draft.pk, user=self.finance_user)
        invoice, created = issue_invoice(organization=self.order.organization, order_id=self.order.pk, user=self.finance_user)
        retried_invoice, retry_created = issue_invoice(
            organization=self.order.organization,
            order_id=self.order.pk,
            user=self.finance_user,
        )
        self.assertTrue(created)
        self.assertFalse(retry_created)
        self.assertEqual(retried_invoice.pk, invoice.pk)
        self.assertEqual(Invoice.objects.filter(order=self.order).count(), 1)
        self.assertEqual(invoice.order_id, self.order.pk)
        self.assertEqual(AuditEvent.objects.filter(action="invoice.issued").count(), 1)

    def test_partial_and_final_payments_update_status(self):
        invoice, _ = issue_invoice(organization=self.order.organization, order_id=self.order.pk, user=self.finance_user)
        first, created = record_payment(
            organization=self.order.organization,
            invoice_id=invoice.pk,
            amount=Decimal("100.00"),
            method=Payment.Method.CASH,
            idempotency_key=uuid4(),
            user=self.finance_user,
        )
        invoice.refresh_from_db()
        self.assertEqual(first.amount, Decimal("100.00"))
        self.assertTrue(created)
        self.assertEqual(invoice.status, Invoice.Status.PARTIALLY_PAID)

        record_payment(
            organization=self.order.organization,
            invoice_id=invoice.pk,
            amount=Decimal("151.00"),
            method=Payment.Method.BANK_TRANSFER,
            reference="BANK-TEST-1",
            idempotency_key=uuid4(),
            user=self.finance_user,
        )
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.PAID)
        self.assertEqual(invoice.payments.count(), 2)
        self.assertEqual(AuditEvent.objects.filter(action="payment.recorded").count(), 2)

    def test_overpayment_is_rejected_without_creating_a_payment(self):
        invoice, _ = issue_invoice(organization=self.order.organization, order_id=self.order.pk, user=self.finance_user)
        with self.assertRaises(ValidationError):
            record_payment(
                organization=self.order.organization,
                invoice_id=invoice.pk,
                amount=Decimal("251.01"),
                method=Payment.Method.CASH,
                idempotency_key=uuid4(),
                user=self.finance_user,
            )
        self.assertEqual(invoice.payments.count(), 0)
        self.assertFalse(AuditEvent.objects.filter(action="payment.recorded").exists())

    def test_replaying_same_idempotency_key_returns_existing_payment(self):
        invoice, _ = issue_invoice(
            organization=self.order.organization,
            order_id=self.order.pk,
            user=self.finance_user,
        )
        key = uuid4()
        first, first_created = record_payment(
            organization=self.order.organization,
            invoice_id=invoice.pk,
            amount=Decimal("100.00"),
            method=Payment.Method.CASH,
            reference="CASH-IDEMP-1",
            idempotency_key=key,
            user=self.finance_user,
        )
        replay, replay_created = record_payment(
            organization=self.order.organization,
            invoice_id=invoice.pk,
            amount=Decimal("100.00"),
            method=Payment.Method.CASH,
            reference="CASH-IDEMP-1",
            idempotency_key=key,
            user=self.finance_user,
        )

        self.assertTrue(first_created)
        self.assertFalse(replay_created)
        self.assertEqual(first.pk, replay.pk)
        self.assertEqual(Payment.objects.filter(invoice=invoice).count(), 1)
        self.assertEqual(AuditEvent.objects.filter(action="payment.recorded").count(), 1)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.PARTIALLY_PAID)

    def test_reusing_idempotency_key_with_different_payload_is_rejected(self):
        invoice, _ = issue_invoice(
            organization=self.order.organization,
            order_id=self.order.pk,
            user=self.finance_user,
        )
        key = uuid4()
        record_payment(
            organization=self.order.organization,
            invoice_id=invoice.pk,
            amount=Decimal("100.00"),
            method=Payment.Method.CASH,
            idempotency_key=key,
            user=self.finance_user,
        )

        with self.assertRaises(ValidationError):
            record_payment(
                organization=self.order.organization,
                invoice_id=invoice.pk,
                amount=Decimal("150.00"),
                method=Payment.Method.CASH,
                idempotency_key=key,
                user=self.finance_user,
            )

        self.assertEqual(Payment.objects.filter(invoice=invoice).count(), 1)
        self.assertEqual(AuditEvent.objects.filter(action="payment.recorded").count(), 1)

    def test_unpaid_invoice_can_be_voided_once_with_reason_and_audit(self):
        invoice, _ = issue_invoice(
            organization=self.order.organization, order_id=self.order.pk, user=self.finance_user
        )
        voided, created = void_invoice(
            organization=self.order.organization, invoice_id=invoice.pk,
            reason="Order cancelled by customer", user=self.finance_user,
        )
        replay, replay_created = void_invoice(
            organization=self.order.organization, invoice_id=invoice.pk,
            reason="Repeated request", user=self.finance_user,
        )
        self.assertTrue(created)
        self.assertFalse(replay_created)
        self.assertEqual(voided.pk, replay.pk)
        self.assertEqual(voided.status, Invoice.Status.VOID)
        self.assertEqual(voided.void_reason, "Order cancelled by customer")
        self.assertEqual(AuditEvent.objects.filter(action="invoice.voided").count(), 1)

    def test_invoice_with_any_payment_cannot_be_voided_even_after_refund(self):
        invoice, _ = issue_invoice(
            organization=self.order.organization, order_id=self.order.pk, user=self.finance_user
        )
        payment, _ = record_payment(
            organization=self.order.organization, invoice_id=invoice.pk,
            amount=Decimal("251.00"), method=Payment.Method.CASH,
            idempotency_key=uuid4(), user=self.finance_user,
        )
        record_refund(
            organization=self.order.organization, invoice_id=invoice.pk, payment_id=payment.pk,
            amount=Decimal("251.00"), reason="Full return", idempotency_key=uuid4(),
            user=self.finance_user,
        )
        with self.assertRaises(ValidationError):
            void_invoice(
                organization=self.order.organization, invoice_id=invoice.pk,
                reason="Should not erase the financial trail", user=self.finance_user,
            )

    def test_partial_and_full_refunds_update_net_invoice_balance(self):
        invoice, _ = issue_invoice(
            organization=self.order.organization, order_id=self.order.pk, user=self.finance_user
        )
        payment, _ = record_payment(
            organization=self.order.organization, invoice_id=invoice.pk,
            amount=Decimal("251.00"), method=Payment.Method.CASH,
            idempotency_key=uuid4(), user=self.finance_user,
        )
        record_refund(
            organization=self.order.organization, invoice_id=invoice.pk, payment_id=payment.pk,
            amount=Decimal("51.00"), reason="Partial return", idempotency_key=uuid4(),
            user=self.finance_user,
        )
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.PARTIALLY_PAID)
        self.assertEqual(payment.refunds.get().amount, Decimal("51.00"))

        record_refund(
            organization=self.order.organization, invoice_id=invoice.pk, payment_id=payment.pk,
            amount=Decimal("200.00"), reason="Remaining return", idempotency_key=uuid4(),
            user=self.finance_user,
        )
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.ISSUED)
        self.assertEqual(invoice.refunds.count(), 2)
        self.assertEqual(AuditEvent.objects.filter(action="payment.refunded").count(), 2)

    def test_refund_cannot_exceed_payment_and_idempotent_replay_is_safe(self):
        invoice, _ = issue_invoice(
            organization=self.order.organization, order_id=self.order.pk, user=self.finance_user
        )
        payment, _ = record_payment(
            organization=self.order.organization, invoice_id=invoice.pk,
            amount=Decimal("100.00"), method=Payment.Method.CASH,
            idempotency_key=uuid4(), user=self.finance_user,
        )
        key = uuid4()
        payload = dict(
            organization=self.order.organization, invoice_id=invoice.pk, payment_id=payment.pk,
            amount=Decimal("40.00"), reason="Returned item", reference="RET-1",
            idempotency_key=key, user=self.finance_user,
        )
        first, created = record_refund(**payload)
        replay, replay_created = record_refund(**payload)
        self.assertTrue(created)
        self.assertFalse(replay_created)
        self.assertEqual(first.pk, replay.pk)
        self.assertEqual(Refund.objects.filter(invoice=invoice).count(), 1)
        with self.assertRaises(ValidationError):
            record_refund(
                **{**payload, "amount": Decimal("41.00")}
            )
        with self.assertRaises(ValidationError):
            record_refund(
                **{**payload, "idempotency_key": uuid4(), "amount": Decimal("61.00")}
            )
        self.assertEqual(Refund.objects.filter(invoice=invoice).count(), 1)
from rest_framework.test import APITestCase

from billing.models import Invoice, Payment
from sales.models import SalesOrder

from testing_helpers import make_customer, make_order, make_product, make_user


class BillingApiRoleTests(APITestCase):
    def setUp(self):
        self.finance_user = make_user("finance_api_test", "finance")
        self.sales_user = make_user("sales_billing_api_test", "sales")
        customer = make_customer(phone="01055557777")
        product = make_product(sku="BILL-API-1", price="90.00")
        self.order = make_order(
            customer=customer,
            product=product,
            quantity=2,
            status=SalesOrder.Status.FULFILLED,
        )

    def test_finance_role_issues_invoice_and_records_payment(self):
        self.client.force_authenticate(self.finance_user)
        response = self.client.post(f"/api/v1/billing/orders/{self.order.pk}/invoice/")
        self.assertEqual(response.status_code, 201)
        invoice_id = response.data["id"]
        self.assertEqual(response.data["total_amount"], "180.00")

        payment = self.client.post(
            f"/api/v1/billing/invoices/{invoice_id}/payments/",
            {
                "idempotency_key": str(uuid4()),
                "amount": "180.00",
                "method": "cash",
                "reference": "CASH-API-1",
            },
            format="json",
        )
        self.assertEqual(payment.status_code, 201)
        self.assertEqual(payment.data["amount"], "180.00")
        self.assertEqual(Payment.objects.filter(invoice_id=invoice_id).count(), 1)
        self.assertEqual(Invoice.objects.get(pk=invoice_id).status, Invoice.Status.PAID)

        refund = self.client.post(
            f"/api/v1/billing/invoices/{invoice_id}/refunds/",
            {"idempotency_key": str(uuid4()), "payment_id": payment.data["id"],
             "amount": "30.00", "reason": "Partial return"},
            format="json",
        )
        self.assertEqual(refund.status_code, 201)
        detail = self.client.get(f"/api/v1/billing/invoices/{invoice_id}/")
        self.assertEqual(Decimal(str(detail.data["paid_amount"])), Decimal("150.00"))
        self.assertEqual(Decimal(str(detail.data["refunded_amount"])), Decimal("30.00"))
        self.assertEqual(Decimal(str(detail.data["remaining_amount"])), Decimal("30.00"))

    def test_sales_role_cannot_record_payment(self):
        invoice = Invoice.objects.create(
            organization=self.order.organization,
            order=self.order,
            invoice_number="INV-BILL-API-2",
            total_amount="180.00",
        )
        self.client.force_authenticate(self.sales_user)
        response = self.client.post(
            f"/api/v1/billing/invoices/{invoice.pk}/payments/",
            {"idempotency_key": str(uuid4()), "amount": "10.00", "method": "cash"},
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(invoice.payments.count(), 0)

    def test_company_cannot_read_or_pay_another_companies_invoice(self):
        invoice, _ = issue_invoice(
            organization=self.order.organization,
            order_id=self.order.pk,
            user=self.finance_user,
        )
        other_organization = Organization.objects.create(
            name="Isolated Finance Company",
            slug="isolated-finance-company",
        )
        other_user = make_user_in_organization(
            "isolated_finance_user",
            "finance",
            other_organization,
        )
        self.client.force_authenticate(other_user)

        listing = self.client.get("/api/v1/billing/invoices/")
        detail = self.client.get(f"/api/v1/billing/invoices/{invoice.pk}/")
        payment = self.client.post(
            f"/api/v1/billing/invoices/{invoice.pk}/payments/",
            {"idempotency_key": str(uuid4()), "amount": "1.00", "method": "cash"},
            format="json",
        )
        refund = self.client.post(
            f"/api/v1/billing/invoices/{invoice.pk}/refunds/",
            {"idempotency_key": str(uuid4()), "payment_id": 1,
             "amount": "1.00", "reason": "Cross-tenant attempt"},
            format="json",
        )

        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data["count"], 0)
        self.assertEqual(detail.status_code, 404)
        self.assertEqual(payment.status_code, 404)
        self.assertEqual(refund.status_code, 404)
        self.assertEqual(invoice.payments.count(), 0)

    def test_finance_can_void_unpaid_invoice_and_cannot_void_paid_invoice(self):
        invoice = Invoice.objects.create(
            organization=self.order.organization,
            order=self.order,
            invoice_number="INV-VOID-API",
            total_amount="180.00",
        )
        self.client.force_authenticate(self.finance_user)
        response = self.client.post(
            f"/api/v1/billing/invoices/{invoice.pk}/void/",
            {"reason": "Customer cancelled"}, format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], Invoice.Status.VOID)
        self.assertEqual(response.data["void_reason"], "Customer cancelled")

    def test_refund_endpoint_records_refund_and_rejects_sales_role(self):
        invoice = Invoice.objects.create(
            organization=self.order.organization,
            order=self.order,
            invoice_number="INV-REFUND-API",
            total_amount="180.00",
        )
        self.client.force_authenticate(self.finance_user)
        payment_response = self.client.post(
            f"/api/v1/billing/invoices/{invoice.pk}/payments/",
            {"idempotency_key": str(uuid4()), "amount": "180.00", "method": "cash"},
            format="json",
        )
        payment_id = payment_response.data["id"]
        refund_response = self.client.post(
            f"/api/v1/billing/invoices/{invoice.pk}/refunds/",
            {"idempotency_key": str(uuid4()), "payment_id": payment_id,
             "amount": "30.00", "reason": "Returned item"},
            format="json",
        )
        self.assertEqual(refund_response.status_code, 201)
        self.assertEqual(Invoice.objects.get(pk=invoice.pk).status, Invoice.Status.PARTIALLY_PAID)

        self.client.force_authenticate(self.sales_user)
        denied = self.client.post(
            f"/api/v1/billing/invoices/{invoice.pk}/refunds/",
            {"idempotency_key": str(uuid4()), "payment_id": payment_id,
             "amount": "10.00", "reason": "Not allowed"},
            format="json",
        )
        self.assertEqual(denied.status_code, 403)


class SupplierBillAndPaymentTests(TestCase):
    def setUp(self):
        self.finance_user = make_user("supplier_bill_finance", "finance")
        self.product = make_product(sku="SUP-BILL-001", price="25.00")
        self.supplier = Supplier.objects.create(
            organization=self.product.organization,
            name="Supplier Bill Source",
        )
        self.order = PurchaseOrder.objects.create(
            organization=self.product.organization,
            supplier=self.supplier,
            order_number="PO-SUP-BILL-001",
            status=PurchaseOrder.Status.RECEIVED,
            created_by=self.finance_user,
        )
        self.order_item = PurchaseOrderItem.objects.create(
            purchase_order=self.order,
            product=self.product,
            product_name=self.product.name,
            product_sku=self.product.sku,
            quantity_ordered=4,
            quantity_received=4,
            unit_cost=Decimal("18.50"),
        )

    def test_issue_supplier_bill_uses_received_quantity_and_is_idempotent(self):
        bill, created = issue_supplier_bill(
            organization=self.order.organization,
            purchase_order_id=self.order.pk,
            supplier_invoice_number="SUP-INV-100",
            user=self.finance_user,
        )
        replay, replay_created = issue_supplier_bill(
            organization=self.order.organization,
            purchase_order_id=self.order.pk,
            supplier_invoice_number="SUP-INV-100",
            user=self.finance_user,
        )
        self.assertTrue(created)
        self.assertFalse(replay_created)
        self.assertEqual(replay.pk, bill.pk)
        self.assertEqual(bill.total_amount, Decimal("74.00"))
        self.assertEqual(bill.items.get().quantity, 4)
        self.assertEqual(AuditEvent.objects.filter(action="supplier_bill.issued").count(), 1)
        with self.assertRaises(ValidationError):
            issue_supplier_bill(
                organization=self.order.organization,
                purchase_order_id=self.order.pk,
                supplier_invoice_number="SUP-INV-OTHER",
                user=self.finance_user,
            )

    def test_partial_order_must_be_cancelled_before_issuing_its_bill(self):
        self.order.status = PurchaseOrder.Status.PARTIALLY_RECEIVED
        self.order.save(update_fields=["status"])
        self.order_item.quantity_ordered = 6
        self.order_item.quantity_received = 4
        self.order_item.save(update_fields=["quantity_ordered", "quantity_received"])
        with self.assertRaises(ValidationError):
            issue_supplier_bill(
                organization=self.order.organization,
                purchase_order_id=self.order.pk,
                supplier_invoice_number="SUP-INV-PARTIAL",
                user=self.finance_user,
            )

        self.order.status = PurchaseOrder.Status.CANCELLED
        self.order.save(update_fields=["status"])
        bill, created = issue_supplier_bill(
            organization=self.order.organization,
            purchase_order_id=self.order.pk,
            supplier_invoice_number="SUP-INV-PARTIAL",
            user=self.finance_user,
        )
        self.assertTrue(created)
        self.assertEqual(bill.total_amount, Decimal("74.00"))

    def test_supplier_invoice_number_cannot_be_reused_for_same_supplier(self):
        issue_supplier_bill(
            organization=self.order.organization,
            purchase_order_id=self.order.pk,
            supplier_invoice_number="SUP-INV-DUPLICATE",
            user=self.finance_user,
        )
        second_order = PurchaseOrder.objects.create(
            organization=self.order.organization,
            supplier=self.supplier,
            order_number="PO-SUP-BILL-002",
            status=PurchaseOrder.Status.RECEIVED,
            created_by=self.finance_user,
        )
        PurchaseOrderItem.objects.create(
            purchase_order=second_order,
            product=self.product,
            product_name=self.product.name,
            product_sku=self.product.sku,
            quantity_ordered=1,
            quantity_received=1,
            unit_cost=Decimal("18.50"),
        )
        with self.assertRaises(ValidationError):
            issue_supplier_bill(
                organization=self.order.organization,
                purchase_order_id=second_order.pk,
                supplier_invoice_number="SUP-INV-DUPLICATE",
                user=self.finance_user,
            )

    def test_partial_and_final_supplier_payments_update_bill_status(self):
        bill, _ = issue_supplier_bill(
            organization=self.order.organization,
            purchase_order_id=self.order.pk,
            supplier_invoice_number="SUP-INV-101",
            user=self.finance_user,
        )
        first, created = record_supplier_payment(
            organization=self.order.organization,
            bill_id=bill.pk,
            amount=Decimal("20.00"),
            method=Payment.Method.BANK_TRANSFER,
            reference="TRANSFER-1",
            idempotency_key=uuid4(),
            user=self.finance_user,
        )
        self.assertTrue(created)
        self.assertEqual(first.amount, Decimal("20.00"))
        bill.refresh_from_db()
        self.assertEqual(bill.status, SupplierBill.Status.PARTIALLY_PAID)

        record_supplier_payment(
            organization=self.order.organization,
            bill_id=bill.pk,
            amount=Decimal("54.00"),
            method=Payment.Method.BANK_TRANSFER,
            idempotency_key=uuid4(),
            user=self.finance_user,
        )
        bill.refresh_from_db()
        self.assertEqual(bill.status, SupplierBill.Status.PAID)
        self.assertEqual(AuditEvent.objects.filter(action="supplier_payment.recorded").count(), 2)

    def test_supplier_payment_rejects_overpayment_and_replays_idempotently(self):
        bill, _ = issue_supplier_bill(
            organization=self.order.organization,
            purchase_order_id=self.order.pk,
            supplier_invoice_number="SUP-INV-102",
            user=self.finance_user,
        )
        key = uuid4()
        payload = {
            "organization": self.order.organization,
            "bill_id": bill.pk,
            "amount": Decimal("20.00"),
            "method": Payment.Method.CASH,
            "reference": "CASH-1",
            "idempotency_key": key,
            "user": self.finance_user,
        }
        first, created = record_supplier_payment(**payload)
        replay, replay_created = record_supplier_payment(**payload)
        self.assertTrue(created)
        self.assertFalse(replay_created)
        self.assertEqual(first.pk, replay.pk)
        with self.assertRaises(ValidationError):
            record_supplier_payment(**{**payload, "amount": Decimal("20.01")})
        with self.assertRaises(ValidationError):
            record_supplier_payment(
                **{**payload, "idempotency_key": uuid4(), "amount": Decimal("54.01")}
            )
        self.assertEqual(bill.payments.count(), 1)


class SupplierBillApiTests(APITestCase):
    def setUp(self):
        self.finance_user = make_user("supplier_bill_api_finance", "finance")
        self.inventory_user = make_user("supplier_bill_api_inventory", "inventory")
        self.product = make_product(sku="SUP-BILL-API-001")
        self.supplier = Supplier.objects.create(
            organization=self.product.organization,
            name="Supplier Bill API Source",
        )
        self.order = PurchaseOrder.objects.create(
            organization=self.product.organization,
            supplier=self.supplier,
            order_number="PO-SUP-BILL-API-001",
            status=PurchaseOrder.Status.RECEIVED,
            created_by=self.finance_user,
        )
        PurchaseOrderItem.objects.create(
            purchase_order=self.order,
            product=self.product,
            product_name=self.product.name,
            product_sku=self.product.sku,
            quantity_ordered=2,
            quantity_received=2,
            unit_cost=Decimal("30.00"),
        )

    def test_finance_can_issue_and_pay_supplier_bill(self):
        self.client.force_authenticate(self.finance_user)
        issued = self.client.post(
            f"/api/v1/billing/purchase-orders/{self.order.pk}/supplier-bill/",
            {"supplier_invoice_number": "VENDOR-API-001"},
            format="json",
        )
        self.assertEqual(issued.status_code, 201, issued.data)
        bill_id = issued.data["id"]
        self.assertEqual(Decimal(str(issued.data["total_amount"])), Decimal("60.00"))
        payment = self.client.post(
            f"/api/v1/billing/supplier-bills/{bill_id}/payments/",
            {"idempotency_key": str(uuid4()), "amount": "60.00", "method": "bank_transfer"},
            format="json",
        )
        self.assertEqual(payment.status_code, 201)
        detail = self.client.get(f"/api/v1/billing/supplier-bills/{bill_id}/")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["status"], SupplierBill.Status.PAID)
        self.assertEqual(Decimal(str(detail.data["remaining_amount"])), Decimal("0.00"))

    def test_inventory_cannot_issue_supplier_bill(self):
        self.client.force_authenticate(self.inventory_user)
        response = self.client.post(
            f"/api/v1/billing/purchase-orders/{self.order.pk}/supplier-bill/",
            {"supplier_invoice_number": "VENDOR-DENIED"},
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(SupplierBill.objects.exists())

    def test_company_cannot_issue_supplier_bill_for_another_company_order(self):
        other_organization = Organization.objects.create(
            name="Other Accounts Payable Company",
            slug="other-accounts-payable-company",
        )
        other_user = make_user_in_organization(
            "other_accounts_payable_finance", "finance", other_organization
        )
        self.client.force_authenticate(other_user)
        response = self.client.post(
            f"/api/v1/billing/purchase-orders/{self.order.pk}/supplier-bill/",
            {"supplier_invoice_number": "VENDOR-FOREIGN"},
            format="json",
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(SupplierBill.objects.exists())

    def test_company_cannot_record_payment_on_another_company_bill(self):
        bill, _ = issue_supplier_bill(
            organization=self.order.organization,
            purchase_order_id=self.order.pk,
            supplier_invoice_number="VENDOR-FOREIGN-PAYMENT",
            user=self.finance_user,
        )
        other_organization = Organization.objects.create(
            name="Foreign Payment Company",
            slug="foreign-payment-company",
        )
        other_user = make_user_in_organization(
            "foreign_payment_finance", "finance", other_organization
        )
        self.client.force_authenticate(other_user)
        response = self.client.post(
            f"/api/v1/billing/supplier-bills/{bill.pk}/payments/",
            {"idempotency_key": str(uuid4()), "amount": "1.00", "method": "cash"},
            format="json",
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(bill.payments.count(), 0)
