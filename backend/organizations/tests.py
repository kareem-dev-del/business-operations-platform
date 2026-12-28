from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APITestCase

from .models import Membership, Organization


class OrganizationMembershipTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name="Northwind Trading",
            slug="northwind-trading",
        )
        self.user = get_user_model().objects.create_user(
            username="northwind-owner",
            password="not-used-in-this-test",
        )

    def test_membership_assigns_a_role_inside_one_organization(self):
        membership = Membership.objects.create(
            organization=self.organization,
            user=self.user,
            role=Membership.Role.OWNER,
        )

        self.assertEqual(membership.organization, self.organization)
        self.assertEqual(membership.role, Membership.Role.OWNER)
        self.assertTrue(membership.is_active)

    def test_a_user_cannot_have_duplicate_membership_in_one_organization(self):
        Membership.objects.create(
            organization=self.organization,
            user=self.user,
            role=Membership.Role.OWNER,
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Membership.objects.create(
                    organization=self.organization,
                    user=self.user,
                    role=Membership.Role.SALES,
                )

    def test_same_user_can_belong_to_another_organization(self):
        other_organization = Organization.objects.create(
            name="Southwind Goods",
            slug="southwind-goods",
        )
        first = Membership.objects.create(
            organization=self.organization,
            user=self.user,
            role=Membership.Role.OWNER,
        )
        second = Membership.objects.create(
            organization=other_organization,
            user=self.user,
            role=Membership.Role.SALES,
        )

        self.assertNotEqual(first.organization_id, second.organization_id)
        self.assertEqual(self.user.organization_memberships.count(), 2)


class OrganizationRegistrationApiTests(APITestCase):
    def setUp(self):
        self.registration_data = {
            "company_name": "Summit Office Goods",
            "username": "summit_owner",
            "email": "owner@summit.example.test",
            "password": "Rivers!Juniper58-Beacon",
            "password_confirm": "Rivers!Juniper58-Beacon",
        }

    def test_registration_creates_company_user_and_owner_membership_atomically(self):
        response = self.client.post(
            "/api/v1/organizations/register/",
            self.registration_data,
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["company_name"], "Summit Office Goods")
        self.assertEqual(response.data["role"], Membership.Role.OWNER)
        user = get_user_model().objects.get(username="summit_owner")
        membership = user.organization_memberships.get()
        self.assertTrue(user.check_password(self.registration_data["password"]))
        self.assertEqual(membership.role, Membership.Role.OWNER)
        self.assertEqual(membership.organization_id, response.data["organization_id"])
        self.assertNotIn("password", response.data)

        self.client.force_authenticate(user)
        own_company_data = self.client.get("/api/v1/customers/")
        self.assertEqual(own_company_data.status_code, 200)
        self.assertEqual(own_company_data.data["count"], 0)

    def test_password_mismatch_does_not_create_an_account_or_company(self):
        data = {**self.registration_data, "password_confirm": "different"}

        response = self.client.post(
            "/api/v1/organizations/register/",
            data,
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(get_user_model().objects.filter(username="summit_owner").exists())
        self.assertFalse(Organization.objects.filter(name="Summit Office Goods").exists())
