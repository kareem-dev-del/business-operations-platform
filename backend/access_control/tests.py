from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APITestCase

from testing_helpers import make_user


class RoleSetupCommandTests(TestCase):
    def test_setup_roles_is_idempotent(self):
        call_command("setup_roles", verbosity=0)
        call_command("setup_roles", verbosity=0)
        self.assertEqual(
            set(Group.objects.values_list("name", flat=True)),
            {"sales", "inventory", "finance", "support", "manager"},
        )


class UnassignedUserAccessTests(APITestCase):
    def test_authenticated_user_without_a_role_is_denied(self):
        user = make_user("unassigned_role_test")
        self.client.force_authenticate(user)
        response = self.client.get("/api/v1/products/")
        self.assertEqual(response.status_code, 403)

    def test_superuser_bypasses_role_group_check(self):
        user = make_user("superuser_role_test", superuser=True)
        self.client.force_authenticate(user)
        response = self.client.get("/api/v1/products/")
        self.assertEqual(response.status_code, 200)
