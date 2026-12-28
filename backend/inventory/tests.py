from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APITestCase

from audit.models import AuditEvent
from crm.models import Product
from inventory.models import StockBalance, StockMovement
from inventory.services import receive_stock
from organizations.models import Organization

from testing_helpers import make_product, make_user, make_user_in_organization


class StockReceiptServiceTests(TestCase):
    def setUp(self):
        self.product = make_product(sku="STOCK-001")
        self.user = make_user("warehouse_test", "inventory")

    def test_receipt_updates_balance_movement_and_audit(self):
        balance, movement = receive_stock(
            organization=self.product.organization,
            product_id=self.product.pk,
            quantity=7,
            reason="Supplier delivery",
            reference="PO-TEST-1",
            user=self.user,
        )
        balance.refresh_from_db()
        self.assertEqual(balance.quantity_on_hand, 7)
        self.assertEqual(balance.quantity_available, 7)
        self.assertEqual(movement.quantity_change, 7)
        self.assertEqual(movement.movement_type, StockMovement.MovementType.RECEIPT)
        self.assertTrue(AuditEvent.objects.filter(action="stock.received", actor=self.user).exists())

    def test_invalid_receipt_does_not_change_stock_or_audit(self):
        with self.assertRaises(ValidationError):
            receive_stock(
                organization=self.product.organization,
                product_id=self.product.pk,
                quantity=0,
                reason="bad",
                user=self.user,
            )
        self.assertFalse(StockBalance.objects.filter(product=self.product).exists())
        self.assertFalse(AuditEvent.objects.filter(action="stock.received").exists())


class StockReceiptApiTests(APITestCase):
    def setUp(self):
        self.product = make_product(sku="STOCK-API-1")
        self.inventory_user = make_user("inventory_api_test", "inventory")
        self.sales_user = make_user("sales_api_test", "sales")

    def test_inventory_role_can_receive_stock(self):
        self.client.force_authenticate(self.inventory_user)
        response = self.client.post(
            "/api/v1/inventory/receipts/",
            {"product_id": self.product.pk, "quantity": 4, "reason": "Initial receipt"},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["quantity_available"], 4)

    def test_sales_role_cannot_receive_stock(self):
        self.client.force_authenticate(self.sales_user)
        response = self.client.post(
            "/api/v1/inventory/receipts/",
            {"product_id": self.product.pk, "quantity": 4, "reason": "Initial receipt"},
            format="json",
        )
        self.assertEqual(response.status_code, 403)

    def test_company_cannot_read_or_receive_stock_for_another_company(self):
        receive_stock(
            organization=self.product.organization,
            product_id=self.product.pk,
            quantity=3,
            reason="Initial stock",
        )
        other_organization = Organization.objects.create(
            name="Isolated Warehouse Company",
            slug="isolated-warehouse-company",
        )
        other_user = make_user_in_organization(
            "isolated_warehouse_user",
            "inventory",
            other_organization,
        )
        self.client.force_authenticate(other_user)

        balance = self.client.get(f"/api/v1/inventory/balances/{self.product.pk}/")
        movements = self.client.get(f"/api/v1/inventory/products/{self.product.pk}/movements/")
        receipt = self.client.post(
            "/api/v1/inventory/receipts/",
            {"product_id": self.product.pk, "quantity": 5, "reason": "Cross-company attempt"},
            format="json",
        )

        self.assertEqual(balance.status_code, 404)
        self.assertEqual(movements.status_code, 404)
        self.assertEqual(receipt.status_code, 400)
        self.assertEqual(StockBalance.objects.get(product=self.product).quantity_on_hand, 3)
