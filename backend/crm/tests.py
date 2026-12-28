from rest_framework.test import APITestCase

from audit.models import AuditEvent
from crm.models import Customer, Product
from organizations.models import Membership, Organization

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

    def test_company_cannot_list_or_open_another_companies_customer(self):
        self.client.force_authenticate(self.sales_user)
        created = self.client.post(
            "/api/v1/customers/",
            {"full_name": "Private Customer", "phone": "01099990000", "email": ""},
            format="json",
        )
        self.assertEqual(created.status_code, 201)

        other_organization = Organization.objects.create(
            name="Second Company",
            slug="second-company",
        )
        other_user = make_user("second_company_sales")
        Membership.objects.create(
            organization=other_organization,
            user=other_user,
            role=Membership.Role.SALES,
        )

        self.client.force_authenticate(other_user)
        listing = self.client.get("/api/v1/customers/")
        detail = self.client.get(f"/api/v1/customers/{created.data['id']}/")

        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data["count"], 0)
        self.assertEqual(detail.status_code, 404)

    def test_same_sku_is_allowed_in_different_companies(self):
        first_company_product = Product.objects.create(
            organization=self.sales_user.organization_memberships.get().organization,
            name="Company A keyboard",
            sku="SHARED-SKU",
            price="50.00",
        )
        other_organization = Organization.objects.create(
            name="Third Company",
            slug="third-company",
        )
        other_user = make_user("third_company_inventory")
        Membership.objects.create(
            organization=other_organization,
            user=other_user,
            role=Membership.Role.INVENTORY,
        )

        self.client.force_authenticate(other_user)
        response = self.client.post(
            "/api/v1/products/",
            {"name": "Company B keyboard", "sku": "SHARED-SKU", "price": "60.00"},
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        second_company_product = Product.objects.get(pk=response.data["id"])
        self.assertNotEqual(
            first_company_product.organization_id,
            second_company_product.organization_id,
        )

    def test_user_with_multiple_company_memberships_must_select_one(self):
        second_organization = Organization.objects.create(
            name="Fourth Company",
            slug="fourth-company",
        )
        Membership.objects.create(
            organization=second_organization,
            user=self.sales_user,
            role=Membership.Role.SALES,
        )

        self.client.force_authenticate(self.sales_user)
        missing_selection = self.client.get("/api/v1/customers/")
        selected_company = self.client.get(
            "/api/v1/customers/",
            HTTP_X_ORGANIZATION_ID=self.sales_user.organization_memberships.first().organization_id,
        )

        self.assertEqual(missing_selection.status_code, 403)
        self.assertEqual(selected_company.status_code, 200)
