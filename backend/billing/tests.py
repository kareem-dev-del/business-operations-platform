from decimal import Decimal
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.test import TestCase

from audit.models import AuditEvent
from billing.models import Invoice, Payment
from billing.services import issue_invoice, record_payment
from organizations.models import Organization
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

        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data["count"], 0)
        self.assertEqual(detail.status_code, 404)
        self.assertEqual(payment.status_code, 404)
        self.assertEqual(invoice.payments.count(), 0)
