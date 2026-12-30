from decimal import Decimal
from datetime import timedelta
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APITestCase

from audit.models import AuditEvent
from billing.models import Invoice, Payment
from inventory.models import StockBalance, StockMovement, StockReservation
from sales.models import Quotation, SalesOrder
from sales.services import cancel_sales_order, confirm_sales_order, fulfill_sales_order
from organizations.models import Organization

from testing_helpers import (
    make_customer,
    make_order,
    make_product,
    make_stock,
    make_user,
    make_user_in_organization,
)


class SalesOrderWorkflowTests(TestCase):
    def setUp(self):
        self.user = make_user("sales_workflow_test", "sales")
        self.customer = make_customer(phone="01033334444")
        self.product = make_product(sku="SALE-001", price="80.00")
        self.balance = make_stock(self.product, on_hand=8)

    def test_confirm_reserves_stock_and_cancel_releases_it(self):
        order = make_order(customer=self.customer, product=self.product, quantity=3)
        confirm_sales_order(organization=order.organization, order_id=order.pk, user=self.user)
        retried_confirmation = confirm_sales_order(
            organization=order.organization,
            order_id=order.pk,
            user=self.user,
        )
        self.balance.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(retried_confirmation.pk, order.pk)
        self.assertEqual(order.status, SalesOrder.Status.CONFIRMED)
        self.assertEqual(self.balance.quantity_reserved, 3)
        self.assertEqual(self.balance.quantity_available, 5)
        self.assertEqual(StockReservation.objects.filter(order_item__order=order).count(), 1)
        self.assertEqual(
            AuditEvent.objects.filter(action="sales_order.confirmed", entity_id=str(order.pk)).count(),
            1,
        )
        self.assertTrue(StockReservation.objects.filter(order_item__order=order, status="active").exists())

        cancel_sales_order(organization=order.organization, order_id=order.pk, user=self.user)
        retried_cancellation = cancel_sales_order(
            organization=order.organization,
            order_id=order.pk,
            user=self.user,
        )
        self.balance.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(retried_cancellation.pk, order.pk)
        self.assertEqual(order.status, SalesOrder.Status.CANCELLED)
        self.assertEqual(self.balance.quantity_reserved, 0)
        self.assertEqual(self.balance.quantity_available, 8)
        self.assertTrue(AuditEvent.objects.filter(action="sales_order.cancelled", entity_id=str(order.pk)).exists())

    def test_fulfillment_decrements_physical_stock_and_writes_audit(self):
        order = make_order(customer=self.customer, product=self.product, quantity=2)
        confirm_sales_order(organization=order.organization, order_id=order.pk, user=self.user)
        fulfill_sales_order(organization=order.organization, order_id=order.pk, user=self.user)
        retried_fulfillment = fulfill_sales_order(
            organization=order.organization,
            order_id=order.pk,
            user=self.user,
        )
        self.balance.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(retried_fulfillment.pk, order.pk)
        self.assertEqual(order.status, SalesOrder.Status.FULFILLED)
        self.assertEqual(self.balance.quantity_on_hand, 6)
        self.assertEqual(self.balance.quantity_reserved, 0)
        self.assertEqual(
            StockMovement.objects.filter(
                reference=f"SO-{order.pk}",
                movement_type=StockMovement.MovementType.DELIVERY,
            ).count(),
            1,
        )
        self.assertTrue(AuditEvent.objects.filter(action="sales_order.fulfilled", entity_id=str(order.pk)).exists())

    def test_confirmation_rejects_insufficient_stock_without_partial_changes(self):
        order = make_order(customer=self.customer, product=self.product, quantity=9)
        with self.assertRaises(ValidationError):
            confirm_sales_order(organization=order.organization, order_id=order.pk, user=self.user)
        self.balance.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(order.status, SalesOrder.Status.DRAFT)
        self.assertEqual(self.balance.quantity_reserved, 0)
        self.assertFalse(StockReservation.objects.filter(order_item__order=order).exists())
        self.assertFalse(AuditEvent.objects.filter(action="sales_order.confirmed", entity_id=str(order.pk)).exists())


class SalesOrderApiTests(APITestCase):
    def test_sales_role_creates_order_and_audit_event(self):
        user = make_user("sales_order_api_test", "sales")
        customer = make_customer(phone="01044445555")
        product = make_product(sku="SALE-API-1")
        self.client.force_authenticate(user)
        response = self.client.post(
            "/api/v1/sales/orders/",
            {"customer_id": customer.pk, "items": [{"product_id": product.pk, "quantity": 2}]},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["status"], SalesOrder.Status.DRAFT)
        self.assertTrue(AuditEvent.objects.filter(action="sales_order.created", actor=user).exists())

    def test_company_cannot_read_or_confirm_another_companies_order(self):
        customer = make_customer(phone="01044447777")
        product = make_product(sku="TENANT-ORDER-1")
        order = make_order(customer=customer, product=product)
        other_organization = Organization.objects.create(
            name="Isolated Sales Company",
            slug="isolated-sales-company",
        )
        other_user = make_user_in_organization(
            "isolated_sales_user",
            "sales",
            other_organization,
        )
        self.client.force_authenticate(other_user)

        listing = self.client.get("/api/v1/sales/orders/")
        detail = self.client.get(f"/api/v1/sales/orders/{order.pk}/")
        confirm = self.client.post(f"/api/v1/sales/orders/{order.pk}/confirm/")
        cross_company_create = self.client.post(
            "/api/v1/sales/orders/",
            {"customer_id": customer.pk, "items": [{"product_id": product.pk, "quantity": 1}]},
            format="json",
        )

        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data["count"], 0)
        self.assertEqual(detail.status_code, 404)
        self.assertEqual(confirm.status_code, 404)
        self.assertEqual(cross_company_create.status_code, 400)
from rest_framework.test import APITestCase

from inventory.models import StockBalance
from sales.models import SalesOrder

from testing_helpers import make_customer, make_product, make_stock, make_user


class SalesFulfillmentApiWorkflowTests(APITestCase):
    def test_sales_confirms_and_inventory_fulfills_order(self):
        sales_user = make_user("sales_flow_api_test", "sales")
        inventory_user = make_user("inventory_flow_api_test", "inventory")
        customer = make_customer(phone="01044446666")
        product = make_product(sku="SALE-FLOW-API-1")
        balance = make_stock(product, on_hand=5)

        self.client.force_authenticate(sales_user)
        created = self.client.post(
            "/api/v1/sales/orders/",
            {"customer_id": customer.pk, "items": [{"product_id": product.pk, "quantity": 2}]},
            format="json",
        )
        self.assertEqual(created.status_code, 201)
        order_id = created.data["id"]

        confirmed = self.client.post(f"/api/v1/sales/orders/{order_id}/confirm/")
        self.assertEqual(confirmed.status_code, 200)
        balance.refresh_from_db()
        self.assertEqual(balance.quantity_reserved, 2)

        denied = self.client.post(f"/api/v1/sales/orders/{order_id}/fulfill/")
        self.assertEqual(denied.status_code, 403)

        self.client.force_authenticate(inventory_user)
        fulfilled = self.client.post(f"/api/v1/sales/orders/{order_id}/fulfill/")
        self.assertEqual(fulfilled.status_code, 200)
        self.assertEqual(fulfilled.data["status"], SalesOrder.Status.FULFILLED)
        balance.refresh_from_db()
        self.assertEqual(balance.quantity_on_hand, 3)
        self.assertEqual(balance.quantity_reserved, 0)


class QuotationApiTests(APITestCase):
    def setUp(self):
        self.sales_user = make_user("quotation_sales", "sales")
        self.inventory_user = make_user("quotation_inventory", "inventory")
        self.customer = make_customer(name="Quotation Customer")
        self.product = make_product(name="Wireless Mouse", sku="QUOTE-MOUSE-1", price="450.00")

    def test_sales_can_create_draft_quotation_with_price_snapshots(self):
        self.client.force_authenticate(self.sales_user)
        response = self.client.post(
            "/api/v1/sales/quotations/",
            {
                "customer_id": self.customer.pk,
                "items": [{"product_id": self.product.pk, "quantity": 2}],
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        quotation = Quotation.objects.get(pk=response.data["id"])
        item = quotation.items.get()
        self.assertEqual(quotation.status, Quotation.Status.DRAFT)
        self.assertEqual(quotation.organization, self.customer.organization)
        self.assertEqual(item.product_name, "Wireless Mouse")
        self.assertEqual(item.product_sku, "QUOTE-MOUSE-1")
        self.assertEqual(item.unit_price, Decimal("450.00"))
        self.assertEqual(response.data["total_amount"], "900.00")
        self.assertTrue(
            AuditEvent.objects.filter(
                action="quotation.created",
                entity_id=str(quotation.pk),
            ).exists()
        )

    def test_quotation_snapshots_do_not_change_when_product_changes(self):
        self.client.force_authenticate(self.sales_user)
        created = self.client.post(
            "/api/v1/sales/quotations/",
            {
                "customer_id": self.customer.pk,
                "items": [{"product_id": self.product.pk, "quantity": 1}],
            },
            format="json",
        )
        self.product.name = "Updated product name"
        self.product.price = "500.00"
        self.product.save(update_fields=["name", "price", "updated_at"])

        detail = self.client.get(f"/api/v1/sales/quotations/{created.data['id']}/")

        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["items"][0]["product_name"], "Wireless Mouse")
        self.assertEqual(detail.data["items"][0]["unit_price"], "450.00")
        self.assertEqual(detail.data["total_amount"], "450.00")

    def test_duplicate_product_in_quotation_is_rejected(self):
        self.client.force_authenticate(self.sales_user)
        response = self.client.post(
            "/api/v1/sales/quotations/",
            {
                "customer_id": self.customer.pk,
                "items": [
                    {"product_id": self.product.pk, "quantity": 1},
                    {"product_id": self.product.pk, "quantity": 2},
                ],
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Quotation.objects.exists())

    def test_inventory_role_cannot_create_quotation(self):
        self.client.force_authenticate(self.inventory_user)
        response = self.client.post(
            "/api/v1/sales/quotations/",
            {
                "customer_id": self.customer.pk,
                "items": [{"product_id": self.product.pk, "quantity": 1}],
            },
            format="json",
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(Quotation.objects.exists())

    def test_company_cannot_read_or_create_quotation_using_other_company_records(self):
        self.client.force_authenticate(self.sales_user)
        created = self.client.post(
            "/api/v1/sales/quotations/",
            {
                "customer_id": self.customer.pk,
                "items": [{"product_id": self.product.pk, "quantity": 1}],
            },
            format="json",
        )
        other_organization = Organization.objects.create(
            name="Quotation Company B",
            slug="quotation-company-b",
        )
        other_user = make_user_in_organization(
            "quotation_company_b_sales",
            "sales",
            other_organization,
        )
        self.client.force_authenticate(other_user)

        detail = self.client.get(f"/api/v1/sales/quotations/{created.data['id']}/")
        cross_company_create = self.client.post(
            "/api/v1/sales/quotations/",
            {
                "customer_id": self.customer.pk,
                "items": [{"product_id": self.product.pk, "quantity": 1}],
            },
            format="json",
        )

        self.assertEqual(detail.status_code, 404)
        self.assertEqual(cross_company_create.status_code, 400)

    def test_accepted_quotation_converts_once_and_preserves_approved_prices(self):
        self.client.force_authenticate(self.sales_user)
        created = self.client.post(
            "/api/v1/sales/quotations/",
            {
                "customer_id": self.customer.pk,
                "items": [{"product_id": self.product.pk, "quantity": 2}],
            },
            format="json",
        )
        quotation_id = created.data["id"]
        self.product.name = "New catalogue name"
        self.product.price = "600.00"
        self.product.save(update_fields=["name", "price", "updated_at"])

        sent = self.client.post(f"/api/v1/sales/quotations/{quotation_id}/send/")
        accepted = self.client.post(f"/api/v1/sales/quotations/{quotation_id}/accept/")
        converted = self.client.post(f"/api/v1/sales/quotations/{quotation_id}/convert/")
        repeated = self.client.post(f"/api/v1/sales/quotations/{quotation_id}/convert/")

        self.assertEqual(sent.status_code, 200)
        self.assertEqual(sent.data["status"], Quotation.Status.SENT)
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.data["status"], Quotation.Status.ACCEPTED)
        self.assertEqual(converted.status_code, 201)
        self.assertEqual(converted.data["status"], SalesOrder.Status.DRAFT)
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(repeated.data["id"], converted.data["id"])

        quotation = Quotation.objects.get(pk=quotation_id)
        order = SalesOrder.objects.get(pk=converted.data["id"])
        order_item = order.items.get()
        self.assertEqual(quotation.status, Quotation.Status.CONVERTED)
        self.assertEqual(quotation.converted_order, order)
        self.assertEqual(order.customer, self.customer)
        self.assertEqual(order_item.product_name, "Wireless Mouse")
        self.assertEqual(order_item.product_sku, "QUOTE-MOUSE-1")
        self.assertEqual(order_item.unit_price, Decimal("450.00"))
        self.assertEqual(order_item.quantity, 2)
        self.assertEqual(SalesOrder.objects.filter(customer=self.customer).count(), 1)

    def test_only_sent_quotation_can_be_accepted_and_only_accepted_can_convert(self):
        self.client.force_authenticate(self.sales_user)
        created = self.client.post(
            "/api/v1/sales/quotations/",
            {
                "customer_id": self.customer.pk,
                "items": [{"product_id": self.product.pk, "quantity": 1}],
            },
            format="json",
        )
        quotation_id = created.data["id"]

        accept_draft = self.client.post(f"/api/v1/sales/quotations/{quotation_id}/accept/")
        convert_draft = self.client.post(f"/api/v1/sales/quotations/{quotation_id}/convert/")

        self.assertEqual(accept_draft.status_code, 400)
        self.assertEqual(convert_draft.status_code, 400)
        self.assertFalse(SalesOrder.objects.filter(customer=self.customer).exists())

    def test_sent_quotation_can_be_rejected(self):
        self.client.force_authenticate(self.sales_user)
        created = self.client.post(
            "/api/v1/sales/quotations/",
            {
                "customer_id": self.customer.pk,
                "items": [{"product_id": self.product.pk, "quantity": 1}],
            },
            format="json",
        )
        quotation_id = created.data["id"]

        self.client.post(f"/api/v1/sales/quotations/{quotation_id}/send/")
        rejected = self.client.post(f"/api/v1/sales/quotations/{quotation_id}/reject/")

        self.assertEqual(rejected.status_code, 200)
        self.assertEqual(rejected.data["status"], Quotation.Status.REJECTED)

    def test_expired_sent_quotation_cannot_be_accepted(self):
        self.client.force_authenticate(self.sales_user)
        created = self.client.post(
            "/api/v1/sales/quotations/",
            {
                "customer_id": self.customer.pk,
                "valid_until": timezone.localdate().isoformat(),
                "items": [{"product_id": self.product.pk, "quantity": 1}],
            },
            format="json",
        )
        quotation_id = created.data["id"]
        self.client.post(f"/api/v1/sales/quotations/{quotation_id}/send/")
        quotation = Quotation.objects.get(pk=quotation_id)
        quotation.valid_until = timezone.localdate() - timedelta(days=1)
        quotation.save(update_fields=["valid_until", "updated_at"])

        accepted = self.client.post(f"/api/v1/sales/quotations/{quotation_id}/accept/")
        expired = self.client.post(f"/api/v1/sales/quotations/{quotation_id}/expire/")

        self.assertEqual(accepted.status_code, 400)
        self.assertEqual(expired.status_code, 200)
        self.assertEqual(expired.data["status"], Quotation.Status.EXPIRED)

    def test_company_cannot_convert_another_company_quotation(self):
        self.client.force_authenticate(self.sales_user)
        created = self.client.post(
            "/api/v1/sales/quotations/",
            {
                "customer_id": self.customer.pk,
                "items": [{"product_id": self.product.pk, "quantity": 1}],
            },
            format="json",
        )
        quotation_id = created.data["id"]
        self.client.post(f"/api/v1/sales/quotations/{quotation_id}/send/")
        self.client.post(f"/api/v1/sales/quotations/{quotation_id}/accept/")
        other_organization = Organization.objects.create(
            name="Quotation Company C",
            slug="quotation-company-c",
        )
        other_user = make_user_in_organization(
            "quotation_company_c_sales",
            "sales",
            other_organization,
        )
        self.client.force_authenticate(other_user)

        response = self.client.post(f"/api/v1/sales/quotations/{quotation_id}/convert/")

        self.assertEqual(response.status_code, 404)
        self.assertFalse(SalesOrder.objects.filter(customer=self.customer).exists())

    def test_sales_can_edit_draft_and_replace_quotation_items(self):
        replacement_product = make_product(
            name="USB Hub",
            sku="QUOTE-HUB-1",
            price="200.00",
        )
        self.client.force_authenticate(self.sales_user)
        created = self.client.post(
            "/api/v1/sales/quotations/",
            {
                "customer_id": self.customer.pk,
                "items": [{"product_id": self.product.pk, "quantity": 1}],
            },
            format="json",
        )

        updated = self.client.patch(
            f"/api/v1/sales/quotations/{created.data['id']}/",
            {
                "valid_until": "2027-02-15",
                "items": [{"product_id": replacement_product.pk, "quantity": 3}],
            },
            format="json",
        )

        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.data["valid_until"], "2027-02-15")
        self.assertEqual(updated.data["items"][0]["product_name"], "USB Hub")
        self.assertEqual(updated.data["items"][0]["quantity"], 3)
        self.assertEqual(updated.data["total_amount"], "600.00")
        self.assertTrue(
            AuditEvent.objects.filter(
                action="quotation.updated",
                entity_id=str(created.data["id"]),
            ).exists()
        )

    def test_sent_quotation_is_immutable(self):
        self.client.force_authenticate(self.sales_user)
        created = self.client.post(
            "/api/v1/sales/quotations/",
            {
                "customer_id": self.customer.pk,
                "items": [{"product_id": self.product.pk, "quantity": 1}],
            },
            format="json",
        )
        quotation_id = created.data["id"]
        self.client.post(f"/api/v1/sales/quotations/{quotation_id}/send/")

        response = self.client.patch(
            f"/api/v1/sales/quotations/{quotation_id}/",
            {"valid_until": "2027-02-15"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        quotation = Quotation.objects.get(pk=quotation_id)
        self.assertEqual(quotation.status, Quotation.Status.SENT)
        self.assertIsNone(quotation.valid_until)

    def test_draft_quotation_cannot_be_changed_to_another_company_customer(self):
        self.client.force_authenticate(self.sales_user)
        created = self.client.post(
            "/api/v1/sales/quotations/",
            {
                "customer_id": self.customer.pk,
                "items": [{"product_id": self.product.pk, "quantity": 1}],
            },
            format="json",
        )
        other_organization = Organization.objects.create(
            name="Quotation Customer Company",
            slug="quotation-customer-company",
        )
        other_customer = make_customer(
            name="Other company customer",
            phone="01021212121",
            organization=other_organization,
        )

        response = self.client.patch(
            f"/api/v1/sales/quotations/{created.data['id']}/",
            {"customer_id": other_customer.pk},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        quotation = Quotation.objects.get(pk=created.data["id"])
        self.assertEqual(quotation.customer, self.customer)


class OrderToCashApiWorkflowTests(APITestCase):
    """Exercise the customer-to-cash path across CRM, sales, stock, and billing APIs."""

    def setUp(self):
        self.sales_user = make_user("otc_sales_user", "sales")
        self.inventory_user = make_user("otc_inventory_user", "inventory")
        self.finance_user = make_user("otc_finance_user", "finance")
        self.customer = make_customer(
            name="Order to Cash Customer",
            phone="01077778888",
            email="otc.customer@example.test",
        )
        self.product = make_product(
            name="Order to Cash Product",
            sku="OTC-001",
            price="125.50",
        )
        self.balance = make_stock(self.product, on_hand=5)

    def test_accepted_quotation_is_fulfilled_invoiced_and_paid(self):
        self.client.force_authenticate(self.sales_user)
        created_quote = self.client.post(
            "/api/v1/sales/quotations/",
            {
                "customer_id": self.customer.pk,
                "items": [{"product_id": self.product.pk, "quantity": 2}],
            },
            format="json",
        )
        self.assertEqual(created_quote.status_code, 201)
        quote_id = created_quote.data["id"]

        sent_quote = self.client.post(f"/api/v1/sales/quotations/{quote_id}/send/")
        accepted_quote = self.client.post(f"/api/v1/sales/quotations/{quote_id}/accept/")
        converted_order = self.client.post(f"/api/v1/sales/quotations/{quote_id}/convert/")
        self.assertEqual(sent_quote.status_code, 200)
        self.assertEqual(accepted_quote.status_code, 200)
        self.assertEqual(converted_order.status_code, 201)
        order_id = converted_order.data["id"]

        confirmed_order = self.client.post(f"/api/v1/sales/orders/{order_id}/confirm/")
        retried_confirmation = self.client.post(f"/api/v1/sales/orders/{order_id}/confirm/")
        self.assertEqual(confirmed_order.status_code, 200)
        self.assertEqual(retried_confirmation.status_code, 200)
        self.assertEqual(confirmed_order.data["status"], SalesOrder.Status.CONFIRMED)
        self.balance.refresh_from_db()
        self.assertEqual(self.balance.quantity_reserved, 2)
        self.assertEqual(self.balance.quantity_available, 3)

        self.client.force_authenticate(self.inventory_user)
        fulfilled_order = self.client.post(f"/api/v1/sales/orders/{order_id}/fulfill/")
        retried_fulfillment = self.client.post(f"/api/v1/sales/orders/{order_id}/fulfill/")
        self.assertEqual(fulfilled_order.status_code, 200)
        self.assertEqual(retried_fulfillment.status_code, 200)
        self.assertEqual(fulfilled_order.data["status"], SalesOrder.Status.FULFILLED)
        self.balance.refresh_from_db()
        self.assertEqual(self.balance.quantity_on_hand, 3)
        self.assertEqual(self.balance.quantity_reserved, 0)
        movement = StockMovement.objects.get(
            organization=self.customer.organization,
            product=self.product,
            movement_type=StockMovement.MovementType.DELIVERY,
            reference=f"SO-{order_id}",
        )
        self.assertEqual(movement.quantity_change, -2)

        self.client.force_authenticate(self.finance_user)
        issued_invoice = self.client.post(
            f"/api/v1/billing/orders/{order_id}/invoice/"
        )
        retried_invoice = self.client.post(
            f"/api/v1/billing/orders/{order_id}/invoice/"
        )
        self.assertEqual(issued_invoice.status_code, 201)
        self.assertEqual(retried_invoice.status_code, 200)
        self.assertEqual(retried_invoice.data["id"], issued_invoice.data["id"])
        invoice_id = issued_invoice.data["id"]
        self.assertEqual(issued_invoice.data["total_amount"], "251.00")

        first_payment_payload = {
            "idempotency_key": str(uuid4()),
            "amount": "100.00",
            "method": Payment.Method.CASH,
        }
        first_payment = self.client.post(
            f"/api/v1/billing/invoices/{invoice_id}/payments/",
            first_payment_payload,
            format="json",
        )
        retried_payment = self.client.post(
            f"/api/v1/billing/invoices/{invoice_id}/payments/",
            first_payment_payload,
            format="json",
        )
        partial_invoice = self.client.get(f"/api/v1/billing/invoices/{invoice_id}/")
        final_payment = self.client.post(
            f"/api/v1/billing/invoices/{invoice_id}/payments/",
            {
                "amount": "151.00",
                "method": Payment.Method.BANK_TRANSFER,
                "reference": "OTC-BANK-001",
                "idempotency_key": str(uuid4()),
            },
            format="json",
        )
        paid_invoice = self.client.get(f"/api/v1/billing/invoices/{invoice_id}/")

        self.assertEqual(first_payment.status_code, 201)
        self.assertEqual(retried_payment.status_code, 200)
        self.assertEqual(retried_payment.data["id"], first_payment.data["id"])
        self.assertEqual(partial_invoice.data["status"], Invoice.Status.PARTIALLY_PAID)
        self.assertEqual(partial_invoice.data["remaining_amount"], Decimal("151.00"))
        self.assertEqual(final_payment.status_code, 201)
        self.assertEqual(paid_invoice.data["status"], Invoice.Status.PAID)
        self.assertEqual(paid_invoice.data["paid_amount"], Decimal("251.00"))
        self.assertEqual(paid_invoice.data["remaining_amount"], Decimal("0.00"))
        self.assertEqual(Payment.objects.filter(invoice_id=invoice_id).count(), 2)
        self.assertEqual(Invoice.objects.filter(order_id=order_id).count(), 1)

        expected_audit_actions = {
            "quotation.sent",
            "quotation.accepted",
            "quotation.converted",
            "sales_order.confirmed",
            "sales_order.fulfilled",
            "invoice.issued",
            "payment.recorded",
        }
        actual_audit_actions = set(
            AuditEvent.objects.filter(organization=self.customer.organization).values_list(
                "action",
                flat=True,
            )
        )
        self.assertTrue(expected_audit_actions.issubset(actual_audit_actions))
