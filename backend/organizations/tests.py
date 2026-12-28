from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase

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
