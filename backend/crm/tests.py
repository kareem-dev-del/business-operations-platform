from rest_framework.test import APITestCase
from django.utils import timezone

from audit.models import AuditEvent
from crm.models import Customer, Lead, LeadActivity, Product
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


class LeadApiTests(APITestCase):
    def setUp(self):
        self.sales_user = make_user("lead_sales", "sales")
        self.inventory_user = make_user("lead_inventory", "inventory")

    def test_sales_can_create_lead_and_creation_is_audited(self):
        self.client.force_authenticate(self.sales_user)
        response = self.client.post(
            "/api/v1/leads/",
            {
                "full_name": "Mona Ali",
                "phone": "01012345678",
                "source": Lead.Source.REFERRAL,
                "notes": "Interested in a business account.",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        lead = Lead.objects.get(pk=response.data["id"])
        self.assertEqual(lead.organization, self.sales_user.organization_memberships.get().organization)
        self.assertEqual(lead.created_by, self.sales_user)
        self.assertEqual(lead.status, Lead.Status.NEW)
        self.assertTrue(AuditEvent.objects.filter(action="lead.created", entity_id=lead.pk).exists())

    def test_lead_requires_at_least_one_contact_method(self):
        self.client.force_authenticate(self.sales_user)
        response = self.client.post(
            "/api/v1/leads/",
            {"full_name": "No Contact", "phone": "", "email": ""},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Lead.objects.filter(full_name="No Contact").exists())

    def test_sales_can_filter_leads_by_pipeline_status(self):
        organization = self.sales_user.organization_memberships.get().organization
        Lead.objects.create(
            organization=organization,
            full_name="New lead",
            phone="01011112222",
        )
        qualified = Lead.objects.create(
            organization=organization,
            full_name="Qualified lead",
            email="qualified@example.test",
            status=Lead.Status.QUALIFIED,
        )

        self.client.force_authenticate(self.sales_user)
        response = self.client.get("/api/v1/leads/?status=qualified")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["id"], qualified.pk)

    def test_leads_are_isolated_between_companies(self):
        self.client.force_authenticate(self.sales_user)
        created = self.client.post(
            "/api/v1/leads/",
            {"full_name": "Private lead", "email": "private@example.test"},
            format="json",
        )
        self.assertEqual(created.status_code, 201)

        other_organization = Organization.objects.create(
            name="Lead Company B",
            slug="lead-company-b",
        )
        other_user = make_user("lead_company_b_sales")
        Membership.objects.create(
            organization=other_organization,
            user=other_user,
            role=Membership.Role.SALES,
        )
        self.client.force_authenticate(other_user)

        listing = self.client.get("/api/v1/leads/")
        detail = self.client.get(f"/api/v1/leads/{created.data['id']}/")

        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data["count"], 0)
        self.assertEqual(detail.status_code, 404)

    def test_inventory_role_cannot_create_or_read_leads(self):
        self.client.force_authenticate(self.inventory_user)
        create = self.client.post(
            "/api/v1/leads/",
            {"full_name": "Blocked lead", "phone": "01022223333"},
            format="json",
        )
        listing = self.client.get("/api/v1/leads/")

        self.assertEqual(create.status_code, 403)
        self.assertEqual(listing.status_code, 403)
        self.assertFalse(Lead.objects.filter(full_name="Blocked lead").exists())

    def test_lead_cannot_be_assigned_to_user_from_another_company(self):
        other_organization = Organization.objects.create(
            name="Lead Company C",
            slug="lead-company-c",
        )
        other_user = make_user("lead_company_c_sales")
        Membership.objects.create(
            organization=other_organization,
            user=other_user,
            role=Membership.Role.SALES,
        )

        self.client.force_authenticate(self.sales_user)
        response = self.client.post(
            "/api/v1/leads/",
            {
                "full_name": "Wrong assignment",
                "phone": "01033334444",
                "assigned_to_id": other_user.pk,
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Lead.objects.filter(full_name="Wrong assignment").exists())

    def test_sales_can_update_lead_stage_and_update_is_audited(self):
        organization = self.sales_user.organization_memberships.get().organization
        lead = Lead.objects.create(
            organization=organization,
            full_name="Follow-up lead",
            phone="01044445555",
        )
        self.client.force_authenticate(self.sales_user)

        response = self.client.patch(
            f"/api/v1/leads/{lead.pk}/",
            {"status": Lead.Status.CONTACTED},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        lead.refresh_from_db()
        self.assertEqual(lead.status, Lead.Status.CONTACTED)
        self.assertTrue(AuditEvent.objects.filter(action="lead.updated", entity_id=lead.pk).exists())

    def test_qualified_lead_converts_to_customer_and_records_the_link(self):
        organization = self.sales_user.organization_memberships.get().organization
        lead = Lead.objects.create(
            organization=organization,
            full_name="Ready to buy",
            phone="01055556666",
            email="ready@example.test",
            status=Lead.Status.QUALIFIED,
        )
        self.client.force_authenticate(self.sales_user)

        response = self.client.post(f"/api/v1/leads/{lead.pk}/convert/", format="json")

        self.assertEqual(response.status_code, 201)
        lead.refresh_from_db()
        customer = Customer.objects.get(pk=response.data["converted_customer_id"])
        self.assertEqual(lead.status, Lead.Status.CONVERTED)
        self.assertEqual(lead.converted_customer, customer)
        self.assertIsNotNone(lead.converted_at)
        self.assertEqual(customer.full_name, lead.full_name)
        self.assertEqual(customer.phone, lead.phone)
        self.assertTrue(AuditEvent.objects.filter(action="lead.converted", entity_id=lead.pk).exists())

    def test_repeating_conversion_returns_same_customer(self):
        organization = self.sales_user.organization_memberships.get().organization
        lead = Lead.objects.create(
            organization=organization,
            full_name="Repeat request",
            phone="01066667777",
            status=Lead.Status.QUALIFIED,
        )
        self.client.force_authenticate(self.sales_user)

        first = self.client.post(f"/api/v1/leads/{lead.pk}/convert/", format="json")
        second = self.client.post(f"/api/v1/leads/{lead.pk}/convert/", format="json")

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.data["converted_customer_id"], second.data["converted_customer_id"])
        self.assertEqual(Customer.objects.filter(full_name="Repeat request").count(), 1)

    def test_only_qualified_leads_can_be_converted(self):
        organization = self.sales_user.organization_memberships.get().organization
        lead = Lead.objects.create(
            organization=organization,
            full_name="Not qualified yet",
            phone="01077778888",
        )
        self.client.force_authenticate(self.sales_user)

        response = self.client.post(f"/api/v1/leads/{lead.pk}/convert/", format="json")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Customer.objects.filter(full_name="Not qualified yet").exists())

    def test_email_only_lead_needs_phone_before_customer_conversion(self):
        organization = self.sales_user.organization_memberships.get().organization
        lead = Lead.objects.create(
            organization=organization,
            full_name="Email-only lead",
            email="email-only@example.test",
            status=Lead.Status.QUALIFIED,
        )
        self.client.force_authenticate(self.sales_user)

        response = self.client.post(f"/api/v1/leads/{lead.pk}/convert/", format="json")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Customer.objects.filter(email="email-only@example.test").exists())

    def test_conversion_action_cannot_be_replaced_by_normal_status_update(self):
        organization = self.sales_user.organization_memberships.get().organization
        lead = Lead.objects.create(
            organization=organization,
            full_name="Needs conversion action",
            phone="01088889999",
            status=Lead.Status.QUALIFIED,
        )
        self.client.force_authenticate(self.sales_user)

        response = self.client.patch(
            f"/api/v1/leads/{lead.pk}/",
            {"status": Lead.Status.CONVERTED},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        lead.refresh_from_db()
        self.assertEqual(lead.status, Lead.Status.QUALIFIED)

    def test_company_cannot_convert_another_companies_lead(self):
        first_organization = self.sales_user.organization_memberships.get().organization
        lead = Lead.objects.create(
            organization=first_organization,
            full_name="Private qualified lead",
            phone="01099991111",
            status=Lead.Status.QUALIFIED,
        )
        other_organization = Organization.objects.create(
            name="Lead Company D",
            slug="lead-company-d",
        )
        other_user = make_user("lead_company_d_sales")
        Membership.objects.create(
            organization=other_organization,
            user=other_user,
            role=Membership.Role.SALES,
        )
        self.client.force_authenticate(other_user)

        response = self.client.post(f"/api/v1/leads/{lead.pk}/convert/", format="json")

        self.assertEqual(response.status_code, 404)
        self.assertFalse(Customer.objects.filter(full_name="Private qualified lead").exists())

    def test_converted_lead_cannot_be_edited(self):
        organization = self.sales_user.organization_memberships.get().organization
        customer = Customer.objects.create(
            organization=organization,
            full_name="Converted customer",
            phone="01000001111",
        )
        lead = Lead.objects.create(
            organization=organization,
            full_name="Converted lead",
            phone="01000001111",
            status=Lead.Status.CONVERTED,
            converted_customer=customer,
            converted_at=timezone.now(),
        )
        self.client.force_authenticate(self.sales_user)

        response = self.client.patch(
            f"/api/v1/leads/{lead.pk}/",
            {"full_name": "Changed through lead"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        lead.refresh_from_db()
        self.assertEqual(lead.full_name, "Converted lead")

    def test_sales_can_add_and_read_lead_activity(self):
        organization = self.sales_user.organization_memberships.get().organization
        lead = Lead.objects.create(
            organization=organization,
            full_name="Activity lead",
            phone="01012121212",
        )
        self.client.force_authenticate(self.sales_user)

        created = self.client.post(
            f"/api/v1/leads/{lead.pk}/activities/",
            {
                "activity_type": LeadActivity.ActivityType.CALL,
                "subject": "First call",
                "body": "Asked for a product catalogue.",
            },
            format="json",
        )
        listing = self.client.get(f"/api/v1/leads/{lead.pk}/activities/")

        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.data["lead_id"], lead.pk)
        self.assertEqual(created.data["created_by_id"], self.sales_user.pk)
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data["count"], 1)
        self.assertTrue(
            AuditEvent.objects.filter(
                action="lead.activity_created",
                entity_id=created.data["id"],
            ).exists()
        )

    def test_activity_history_is_scoped_to_the_company(self):
        first_organization = self.sales_user.organization_memberships.get().organization
        lead = Lead.objects.create(
            organization=first_organization,
            full_name="Private activity lead",
            phone="01013131313",
        )
        LeadActivity.objects.create(
            organization=first_organization,
            lead=lead,
            activity_type=LeadActivity.ActivityType.NOTE,
            subject="Private note",
        )
        other_organization = Organization.objects.create(
            name="Activity Company B",
            slug="activity-company-b",
        )
        other_user = make_user("activity_company_b_sales")
        Membership.objects.create(
            organization=other_organization,
            user=other_user,
            role=Membership.Role.SALES,
        )
        self.client.force_authenticate(other_user)

        response = self.client.get(f"/api/v1/leads/{lead.pk}/activities/")

        self.assertEqual(response.status_code, 404)

    def test_inventory_role_cannot_record_lead_activities(self):
        organization = self.inventory_user.organization_memberships.get().organization
        lead = Lead.objects.create(
            organization=organization,
            full_name="Restricted activity lead",
            phone="01014141414",
        )
        self.client.force_authenticate(self.inventory_user)

        response = self.client.post(
            f"/api/v1/leads/{lead.pk}/activities/",
            {
                "activity_type": LeadActivity.ActivityType.NOTE,
                "subject": "Attempted note",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(LeadActivity.objects.filter(subject="Attempted note").exists())

    def test_converted_lead_rejects_new_activities(self):
        organization = self.sales_user.organization_memberships.get().organization
        customer = Customer.objects.create(
            organization=organization,
            full_name="Activity customer",
            phone="01015151515",
        )
        lead = Lead.objects.create(
            organization=organization,
            full_name="Converted activity lead",
            phone="01015151515",
            status=Lead.Status.CONVERTED,
            converted_customer=customer,
            converted_at=timezone.now(),
        )
        self.client.force_authenticate(self.sales_user)

        response = self.client.post(
            f"/api/v1/leads/{lead.pk}/activities/",
            {
                "activity_type": LeadActivity.ActivityType.NOTE,
                "subject": "Too late",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(LeadActivity.objects.filter(subject="Too late").exists())
