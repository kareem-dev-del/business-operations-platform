from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APITestCase

from audit.models import AuditEvent
from testing_helpers import make_user, make_user_in_organization

from .models import Membership, Organization, OrganizationInvitation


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


class OrganizationMemberManagementApiTests(APITestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name="Membership Company",
            slug="membership-company",
        )
        self.owner = make_user("membership_owner", superuser=True)
        self.owner_membership = self.owner.organization_memberships.get()
        self.owner_membership.organization = self.organization
        self.owner_membership.save(update_fields=["organization"])
        self.sales_user = make_user_in_organization(
            "membership_sales",
            Membership.Role.SALES,
            self.organization,
        )
        self.sales_membership = self.sales_user.organization_memberships.get()

    def test_owner_can_list_members_of_the_current_company(self):
        self.client.force_authenticate(self.owner)

        response = self.client.get("/api/v1/organizations/members/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 2)
        usernames = {row["username"] for row in response.data["results"]}
        self.assertEqual(usernames, {"membership_owner", "membership_sales"})

    def test_owner_can_change_member_role_and_deactivate_membership(self):
        self.client.force_authenticate(self.owner)

        response = self.client.patch(
            f"/api/v1/organizations/members/{self.sales_membership.pk}/",
            {"role": Membership.Role.FINANCE, "is_active": False},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.sales_membership.refresh_from_db()
        self.assertEqual(self.sales_membership.role, Membership.Role.FINANCE)
        self.assertFalse(self.sales_membership.is_active)
        self.assertTrue(
            AuditEvent.objects.filter(
                action="organization.membership_updated",
                entity_id=str(self.sales_membership.pk),
            ).exists()
        )

    def test_non_owner_cannot_manage_memberships(self):
        manager = make_user_in_organization(
            "membership_manager",
            Membership.Role.MANAGER,
            self.organization,
        )
        self.client.force_authenticate(manager)

        listing = self.client.get("/api/v1/organizations/members/")
        update = self.client.patch(
            f"/api/v1/organizations/members/{self.sales_membership.pk}/",
            {"role": Membership.Role.FINANCE},
            format="json",
        )

        self.assertEqual(listing.status_code, 403)
        self.assertEqual(update.status_code, 403)

    def test_owner_membership_cannot_be_changed_or_deactivated(self):
        self.client.force_authenticate(self.owner)

        response = self.client.patch(
            f"/api/v1/organizations/members/{self.owner_membership.pk}/",
            {"is_active": False},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.owner_membership.refresh_from_db()
        self.assertTrue(self.owner_membership.is_active)
        self.assertEqual(self.owner_membership.role, Membership.Role.OWNER)

    def test_member_from_another_company_is_not_visible_or_editable(self):
        other_organization = Organization.objects.create(
            name="Different Membership Company",
            slug="different-membership-company",
        )
        other_user = make_user_in_organization(
            "different_company_sales",
            Membership.Role.SALES,
            other_organization,
        )
        other_membership = other_user.organization_memberships.get()
        self.client.force_authenticate(self.owner)

        response = self.client.patch(
            f"/api/v1/organizations/members/{other_membership.pk}/",
            {"role": Membership.Role.FINANCE},
            format="json",
        )

        self.assertEqual(response.status_code, 404)
        other_membership.refresh_from_db()
        self.assertEqual(other_membership.role, Membership.Role.SALES)


class OrganizationInvitationApiTests(APITestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name="Invitation Company",
            slug="invitation-company",
        )
        self.owner = make_user("invitation_owner", superuser=True)
        self.owner_membership = self.owner.organization_memberships.get()
        self.owner_membership.organization = self.organization
        self.owner_membership.save(update_fields=["organization"])
        self.client.force_authenticate(self.owner)

    def create_invitation(self, email="new.member@example.test", role=Membership.Role.SALES):
        return self.client.post(
            "/api/v1/organizations/invitations/",
            {"email": email, "role": role},
            format="json",
        )

    def test_owner_creates_invitation_and_raw_token_is_not_listed_again(self):
        response = self.create_invitation()

        self.assertEqual(response.status_code, 201)
        token = response.data["token"]
        self.assertEqual(response.data["status"], "pending")
        invitation = OrganizationInvitation.objects.get(pk=response.data["id"])
        self.assertNotEqual(invitation.token_hash, token)
        self.assertNotIn(token, invitation.token_hash)

        listed = self.client.get("/api/v1/organizations/invitations/")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.data[0]["email"], "new.member@example.test")
        self.assertNotIn("token", listed.data[0])

    def test_invitation_acceptance_creates_user_and_membership_once(self):
        invitation = self.create_invitation()
        token = invitation.data["token"]
        self.client.force_authenticate(user=None)

        accepted = self.client.post(
            "/api/v1/organizations/invitations/accept/",
            {
                "token": token,
                "username": "new_member",
                "password": "Spruce!River58-Window",
                "password_confirm": "Spruce!River58-Window",
            },
            format="json",
        )

        self.assertEqual(accepted.status_code, 200)
        user = get_user_model().objects.get(username="new_member")
        self.assertEqual(user.email, "new.member@example.test")
        membership = user.organization_memberships.get()
        self.assertEqual(membership.organization, self.organization)
        self.assertEqual(membership.role, Membership.Role.SALES)
        self.assertTrue(membership.is_active)
        self.assertTrue(user.check_password("Spruce!River58-Window"))
        self.assertEqual(OrganizationInvitation.objects.get(pk=invitation.data["id"]).status, "accepted")

        retry = self.client.post(
            "/api/v1/organizations/invitations/accept/",
            {
                "token": token,
                "username": "new_member_again",
                "password": "Spruce!River58-Window",
                "password_confirm": "Spruce!River58-Window",
            },
            format="json",
        )
        self.assertEqual(retry.status_code, 400)
        self.assertFalse(get_user_model().objects.filter(username="new_member_again").exists())

    def test_existing_user_must_be_signed_in_with_invited_email(self):
        invitation = self.create_invitation()
        invited_user = get_user_model().objects.create_user(
            username="existing_invitee",
            email="new.member@example.test",
            password="test-password",
        )
        wrong_user = get_user_model().objects.create_user(
            username="wrong_invitee",
            email="someone.else@example.test",
            password="test-password",
        )
        self.client.force_authenticate(wrong_user)
        rejected = self.client.post(
            "/api/v1/organizations/invitations/accept/",
            {"token": invitation.data["token"]},
            format="json",
        )
        self.assertEqual(rejected.status_code, 400)
        self.assertFalse(invited_user.organization_memberships.exists())

        self.client.force_authenticate(invited_user)
        accepted = self.client.post(
            "/api/v1/organizations/invitations/accept/",
            {"token": invitation.data["token"]},
            format="json",
        )
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(invited_user.organization_memberships.get().role, Membership.Role.SALES)

    def test_owner_can_revoke_invitation_and_revoked_token_cannot_be_used(self):
        invitation = self.create_invitation()
        revoked = self.client.post(
            f"/api/v1/organizations/invitations/{invitation.data['id']}/revoke/"
        )
        self.assertEqual(revoked.status_code, 200)
        self.assertEqual(revoked.data["status"], "revoked")

        self.client.force_authenticate(user=None)
        accepted = self.client.post(
            "/api/v1/organizations/invitations/accept/",
            {
                "token": invitation.data["token"],
                "username": "revoked_member",
                "password": "Spruce!River58-Window",
                "password_confirm": "Spruce!River58-Window",
            },
            format="json",
        )
        self.assertEqual(accepted.status_code, 400)
        self.assertFalse(get_user_model().objects.filter(username="revoked_member").exists())

    def test_owner_role_cannot_be_invited_and_open_duplicate_is_rejected(self):
        owner_role = self.create_invitation(role=Membership.Role.OWNER)
        first = self.create_invitation()
        duplicate = self.create_invitation()

        self.assertEqual(owner_role.status_code, 400)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(duplicate.status_code, 400)

    def test_non_owner_cannot_create_or_list_invitations(self):
        sales_user = make_user_in_organization(
            "invitation_sales",
            Membership.Role.SALES,
            self.organization,
        )
        self.client.force_authenticate(sales_user)

        listing = self.client.get("/api/v1/organizations/invitations/")
        creation = self.create_invitation()

        self.assertEqual(listing.status_code, 403)
        self.assertEqual(creation.status_code, 403)

    def test_expired_invitation_cannot_be_accepted(self):
        invitation = self.create_invitation()
        OrganizationInvitation.objects.filter(pk=invitation.data["id"]).update(
            expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.client.force_authenticate(user=None)

        response = self.client.post(
            "/api/v1/organizations/invitations/accept/",
            {
                "token": invitation.data["token"],
                "username": "expired_invitee",
                "password": "Spruce!River58-Window",
                "password_confirm": "Spruce!River58-Window",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(get_user_model().objects.filter(username="expired_invitee").exists())
