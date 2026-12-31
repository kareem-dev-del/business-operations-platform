from decimal import Decimal
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APITestCase

from audit.models import AuditEvent
from crm.models import Product
from inventory.models import StockBalance, StockMovement
from organizations.models import Organization
from procurement.models import PurchaseOrder, PurchaseReceipt, Supplier
from procurement.services import (
    cancel_purchase_order,
    create_purchase_order,
    receive_purchase_order,
    submit_purchase_order,
)

from testing_helpers import make_product, make_user, make_user_in_organization


class PurchaseOrderServiceTests(TestCase):
    def setUp(self):
        self.product = make_product(sku="PROC-001", price="25.00")
        self.user = make_user("procurement_inventory", "inventory")
        self.supplier = Supplier.objects.create(
            organization=self.product.organization,
            name="North Star Supplies",
            email="orders@example.test",
        )

    def make_order(self, quantity=5):
        return create_purchase_order(
            organization=self.product.organization,
            supplier_id=self.supplier.pk,
            items=[{"product": self.product, "quantity": quantity, "unit_cost": Decimal("18.50")}],
            expected_delivery_date=None,
            user=self.user,
        )

    def receive(self, order, item, quantity, key=None, reference="DELIVERY-1"):
        return receive_purchase_order(
            organization=order.organization,
            purchase_order_id=order.pk,
            items=[{"purchase_order_item_id": item.pk, "quantity": quantity}],
            idempotency_key=key or uuid4(),
            reference=reference,
            user=self.user,
        )

    def test_create_snapshots_product_and_cost_and_records_audit(self):
        order = self.make_order()
        item = order.items.get()
        self.product.name = "Renamed after purchasing"
        self.product.sku = "PROC-RENAMED"
        self.product.save(update_fields=["name", "sku", "updated_at"])

        self.assertEqual(order.status, PurchaseOrder.Status.DRAFT)
        self.assertEqual(item.product_name, "Test Product")
        self.assertEqual(item.product_sku, "PROC-001")
        self.assertEqual(item.line_total, Decimal("92.50"))
        self.assertTrue(AuditEvent.objects.filter(action="purchase_order.created").exists())

    def test_submit_and_partial_then_final_receipt_update_stock_once(self):
        order = self.make_order(quantity=5)
        item = order.items.get()
        _, created = submit_purchase_order(
            organization=order.organization, purchase_order_id=order.pk, user=self.user
        )
        self.assertTrue(created)

        receipt, created = self.receive(order, item, 2)
        self.assertTrue(created)
        item.refresh_from_db()
        order.refresh_from_db()
        balance = StockBalance.objects.get(product=self.product)
        self.assertEqual(order.status, PurchaseOrder.Status.PARTIALLY_RECEIVED)
        self.assertEqual(item.quantity_received, 2)
        self.assertEqual(item.quantity_remaining, 3)
        self.assertEqual(balance.quantity_on_hand, 2)
        self.assertEqual(receipt.items.count(), 1)

        self.receive(order, item, 3, reference="DELIVERY-2")
        order.refresh_from_db()
        item.refresh_from_db()
        balance.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.RECEIVED)
        self.assertEqual(item.quantity_received, 5)
        self.assertEqual(balance.quantity_on_hand, 5)
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(), 2)
        self.assertEqual(AuditEvent.objects.filter(action="purchase_order.received").count(), 2)

    def test_receipt_retry_is_idempotent_and_payload_mismatch_is_rejected(self):
        order = self.make_order()
        item = order.items.get()
        submit_purchase_order(
            organization=order.organization, purchase_order_id=order.pk, user=self.user
        )
        key = uuid4()
        first, created = self.receive(order, item, 2, key=key)
        replay, replay_created = self.receive(order, item, 2, key=key)
        self.assertTrue(created)
        self.assertFalse(replay_created)
        self.assertEqual(first.pk, replay.pk)
        self.assertEqual(StockBalance.objects.get(product=self.product).quantity_on_hand, 2)
        self.assertEqual(PurchaseReceipt.objects.filter(purchase_order=order).count(), 1)

        with self.assertRaises(ValidationError):
            self.receive(order, item, 1, key=key)
        self.assertEqual(StockBalance.objects.get(product=self.product).quantity_on_hand, 2)

    def test_over_receipt_leaves_order_stock_movements_and_audit_unchanged(self):
        order = self.make_order(quantity=4)
        item = order.items.get()
        submit_purchase_order(
            organization=order.organization, purchase_order_id=order.pk, user=self.user
        )
        self.receive(order, item, 3)
        events_before = AuditEvent.objects.filter(action="stock.received").count()

        with self.assertRaises(ValidationError):
            self.receive(order, item, 2)

        order.refresh_from_db()
        item.refresh_from_db()
        self.assertEqual(order.status, PurchaseOrder.Status.PARTIALLY_RECEIVED)
        self.assertEqual(item.quantity_received, 3)
        self.assertEqual(StockBalance.objects.get(product=self.product).quantity_on_hand, 3)
        self.assertEqual(StockMovement.objects.filter(product=self.product).count(), 1)
        self.assertEqual(AuditEvent.objects.filter(action="stock.received").count(), events_before)

    def test_partial_order_can_be_cancelled_but_not_received_afterward(self):
        order = self.make_order(quantity=5)
        item = order.items.get()
        submit_purchase_order(
            organization=order.organization, purchase_order_id=order.pk, user=self.user
        )
        self.receive(order, item, 2)
        cancelled, created = cancel_purchase_order(
            organization=order.organization,
            purchase_order_id=order.pk,
            reason="Supplier could not deliver the balance",
            user=self.user,
        )
        self.assertTrue(created)
        self.assertEqual(cancelled.status, PurchaseOrder.Status.CANCELLED)
        self.assertEqual(cancelled.items.get().quantity_received, 2)
        with self.assertRaises(ValidationError):
            self.receive(order, item, 1, reference="AFTER-CANCEL")


class ProcurementApiTests(APITestCase):
    def setUp(self):
        self.product = make_product(sku="PROC-API-001", price="25.00")
        self.inventory_user = make_user("procurement_api_inventory", "inventory")
        self.manager = make_user("procurement_api_manager", "manager")
        self.sales_user = make_user("procurement_api_sales", "sales")
        self.supplier = Supplier.objects.create(
            organization=self.product.organization,
            name="API Supplier",
        )

    def test_inventory_can_create_submit_and_receive_purchase_order(self):
        self.client.force_authenticate(self.inventory_user)
        supplier = self.client.post(
            "/api/v1/procurement/suppliers/",
            {"name": "Second Supplier", "phone": "+20100000000"},
            format="json",
        )
        self.assertEqual(supplier.status_code, 201)

        created = self.client.post(
            "/api/v1/procurement/purchase-orders/",
            {"supplier_id": self.supplier.pk,
             "items": [{"product_id": self.product.pk, "quantity": 3, "unit_cost": "18.50"}]},
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.data)
        order_id = created.data["id"]
        item_id = created.data["items"][0]["id"]
        self.assertEqual(created.data["status"], PurchaseOrder.Status.DRAFT)

        submitted = self.client.post(f"/api/v1/procurement/purchase-orders/{order_id}/submit/")
        self.assertEqual(submitted.status_code, 200)
        self.assertEqual(submitted.data["status"], PurchaseOrder.Status.ORDERED)

        receipt = self.client.post(
            f"/api/v1/procurement/purchase-orders/{order_id}/receipts/",
            {"idempotency_key": str(uuid4()),
             "items": [{"purchase_order_item_id": item_id, "quantity": 3}]},
            format="json",
        )
        self.assertEqual(receipt.status_code, 201)
        detail = self.client.get(f"/api/v1/procurement/purchase-orders/{order_id}/")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.data["status"], PurchaseOrder.Status.RECEIVED)
        self.assertEqual(detail.data["items"][0]["quantity_received"], 3)

    def test_sales_cannot_create_purchase_order(self):
        self.client.force_authenticate(self.sales_user)
        response = self.client.post(
            "/api/v1/procurement/purchase-orders/",
            {"supplier_id": self.supplier.pk,
             "items": [{"product_id": self.product.pk, "quantity": 1, "unit_cost": "10.00"}]},
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(PurchaseOrder.objects.count(), 0)

    def test_company_cannot_read_or_use_another_company_supplier_or_order(self):
        order = create_purchase_order(
            organization=self.product.organization,
            supplier_id=self.supplier.pk,
            items=[{"product": self.product, "quantity": 2, "unit_cost": Decimal("10.00")}],
            user=self.inventory_user,
        )
        other_organization = Organization.objects.create(
            name="Other Procurement Company",
            slug="other-procurement-company",
        )
        other_user = make_user_in_organization(
            "other_procurement_inventory", "inventory", other_organization
        )
        self.client.force_authenticate(other_user)

        supplier_detail = self.client.get(f"/api/v1/procurement/suppliers/{self.supplier.pk}/")
        order_detail = self.client.get(f"/api/v1/procurement/purchase-orders/{order.pk}/")
        foreign_supplier = self.client.post(
            "/api/v1/procurement/purchase-orders/",
            {"supplier_id": self.supplier.pk,
             "items": [{"product_id": self.product.pk, "quantity": 1, "unit_cost": "10.00"}]},
            format="json",
        )
        self.assertEqual(supplier_detail.status_code, 404)
        self.assertEqual(order_detail.status_code, 404)
        self.assertEqual(foreign_supplier.status_code, 400)
