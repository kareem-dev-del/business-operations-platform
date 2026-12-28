from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APITestCase

from audit.models import AuditEvent
from inventory.models import StockBalance, StockReservation
from sales.models import SalesOrder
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
        self.balance.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(order.status, SalesOrder.Status.CONFIRMED)
        self.assertEqual(self.balance.quantity_reserved, 3)
        self.assertEqual(self.balance.quantity_available, 5)
        self.assertTrue(StockReservation.objects.filter(order_item__order=order, status="active").exists())

        cancel_sales_order(organization=order.organization, order_id=order.pk, user=self.user)
        self.balance.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(order.status, SalesOrder.Status.CANCELLED)
        self.assertEqual(self.balance.quantity_reserved, 0)
        self.assertEqual(self.balance.quantity_available, 8)
        self.assertTrue(AuditEvent.objects.filter(action="sales_order.cancelled", entity_id=str(order.pk)).exists())

    def test_fulfillment_decrements_physical_stock_and_writes_audit(self):
        order = make_order(customer=self.customer, product=self.product, quantity=2)
        confirm_sales_order(organization=order.organization, order_id=order.pk, user=self.user)
        fulfill_sales_order(organization=order.organization, order_id=order.pk, user=self.user)
        self.balance.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(order.status, SalesOrder.Status.FULFILLED)
        self.assertEqual(self.balance.quantity_on_hand, 6)
        self.assertEqual(self.balance.quantity_reserved, 0)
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
