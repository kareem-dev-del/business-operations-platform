from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APITestCase

from audit.models import AuditEvent
from audit.services import record_event
from organizations.models import Organization

from testing_helpers import get_test_organization, make_user, make_user_in_organization


class AuditEventModelTests(TestCase):
    def test_event_is_append_only(self):
        event = record_event(
            organization=get_test_organization(),
            action="example.created",
            entity_type="example",
            entity_id=7,
            summary="Example event.",
        )
        event.summary = "Changed summary."
        with self.assertRaises(ValidationError):
            event.save()
        with self.assertRaises(ValidationError):
            event.delete()
        self.assertEqual(AuditEvent.objects.get(pk=event.pk).summary, "Example event.")


class AuditEventApiTests(APITestCase):
    def setUp(self):
        self.manager = make_user("audit_manager_test", "manager")
        self.sales_user = make_user("audit_sales_test", "sales")
        record_event(
            organization=self.sales_user.organization_memberships.get().organization,
            action="sales_order.created",
            entity_type="sales_order",
            entity_id=42,
            summary="Sales order created.",
            actor=self.sales_user,
            metadata={"customer_id": 9},
        )

    def test_manager_can_filter_audit_events(self):
        self.client.force_authenticate(self.manager)
        response = self.client.get("/api/v1/audit/events/?entity_type=sales_order&entity_id=42")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["actor_username"], self.sales_user.username)

    def test_non_manager_cannot_read_audit_events(self):
        self.client.force_authenticate(self.sales_user)
        response = self.client.get("/api/v1/audit/events/")
        self.assertEqual(response.status_code, 403)

    def test_manager_sees_only_audit_events_from_the_selected_company(self):
        other_organization = Organization.objects.create(
            name="Isolated Audit Company",
            slug="isolated-audit-company",
        )
        other_manager = make_user_in_organization(
            "isolated_audit_manager",
            "manager",
            other_organization,
        )
        self.client.force_authenticate(other_manager)

        response = self.client.get("/api/v1/audit/events/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 0)
from rest_framework.test import APITestCase

from audit.models import AuditEvent

from testing_helpers import make_user


class AuditEventReadOnlyApiTests(APITestCase):
    def test_audit_endpoint_does_not_allow_event_creation(self):
        manager = make_user("audit_write_test", "manager")
        self.client.force_authenticate(manager)
        response = self.client.post(
            "/api/v1/audit/events/",
            {
                "action": "forged.event",
                "entity_type": "invoice",
                "entity_id": "1",
                "summary": "Must not be accepted.",
                "metadata": {},
            },
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(AuditEvent.objects.filter(action="forged.event").exists())
