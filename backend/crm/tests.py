from rest_framework.test import APITestCase

from audit.models import AuditEvent
from crm.models import Customer, Product

from testing_helpers import make_user


class CustomerAndProductApiTests(APITestCase):
    def setUp(self):
        self.sales_user = make_user("sales_test", "sales")
        self.inventory_user = make_user("inventory_test", "inventory")

    def test_sales_role_can_create_customer_and_it_is_audited(self):
        self.client.force_authenticate(self.sales_user)
        response = self.client.post(
            "/api/v1/customers/",
            {"full_name": "Nora Test", "phone": "01011112222", "email": "nora@example.test"},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(Customer.objects.filter(full_name="Nora Test").exists())
        self.assertTrue(AuditEvent.objects.filter(action="customer.created").exists())

    def test_inventory_role_cannot_create_customer(self):
        self.client.force_authenticate(self.inventory_user)
        response = self.client.post(
            "/api/v1/customers/",
            {"full_name": "Blocked Test", "phone": "01022223333", "email": ""},
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Customer.objects.filter(full_name="Blocked Test").exists())

    def test_inventory_role_can_create_product_and_sales_cannot(self):
        self.client.force_authenticate(self.inventory_user)
        response = self.client.post(
            "/api/v1/products/",
            {"name": "Keyboard", "sku": "TEST-KB-1", "price": "30.00", "is_active": True},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(Product.objects.filter(sku="TEST-KB-1").exists())

        self.client.force_authenticate(self.sales_user)
        denied = self.client.post(
            "/api/v1/products/",
            {"name": "Blocked", "sku": "TEST-BLOCKED", "price": "5.00", "is_active": True},
            format="json",
        )
        self.assertEqual(denied.status_code, 403)

    def test_negative_product_price_is_rejected(self):
        self.client.force_authenticate(self.inventory_user)
        response = self.client.post(
            "/api/v1/products/",
            {"name": "Invalid", "sku": "TEST-NEG", "price": "-1.00", "is_active": True},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
