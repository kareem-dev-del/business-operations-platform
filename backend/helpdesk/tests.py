from rest_framework.test import APITestCase

from audit.models import AuditEvent
from helpdesk.models import Ticket
from organizations.models import Organization
from sales.models import SalesOrder

from testing_helpers import make_customer, make_order, make_product, make_user, make_user_in_organization


class HelpdeskWorkflowApiTests(APITestCase):
    def setUp(self):
        self.support_user = make_user("support_test", "support")
        self.customer = make_customer(phone="01066667777")
        self.other_customer = make_customer(name="Other Customer", phone="01077778888", email="other@example.test")
        self.product = make_product(sku="HELP-001")
        self.order = make_order(customer=self.customer, product=self.product)
        self.other_order = make_order(customer=self.other_customer, product=self.product)
        self.client.force_authenticate(self.support_user)

    def test_ticket_comment_status_workflow_is_audited(self):
        created = self.client.post(
            "/api/v1/helpdesk/tickets/",
            {
                "customer_id": self.customer.pk,
                "sales_order_id": self.order.pk,
                "subject": "Delivery question",
                "description": "Customer asks about delivery timing.",
                "priority": "high",
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201)
        ticket_id = created.data["id"]
        self.assertEqual(created.data["status"], Ticket.Status.OPEN)

        comment = self.client.post(
            f"/api/v1/helpdesk/tickets/{ticket_id}/comments/",
            {"body": "We are checking the shipment."},
            format="json",
        )
        self.assertEqual(comment.status_code, 201)

        changed = self.client.patch(
            f"/api/v1/helpdesk/tickets/{ticket_id}/status/",
            {"status": Ticket.Status.IN_PROGRESS},
            format="json",
        )
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(changed.data["status"], Ticket.Status.IN_PROGRESS)
        self.assertEqual(AuditEvent.objects.filter(entity_type="ticket", entity_id=str(ticket_id)).count(), 3)

    def test_ticket_rejects_order_from_another_customer(self):
        response = self.client.post(
            "/api/v1/helpdesk/tickets/",
            {
                "customer_id": self.customer.pk,
                "sales_order_id": self.other_order.pk,
                "subject": "Mismatch",
                "description": "This order belongs to somebody else.",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Ticket.objects.count(), 0)

    def test_closed_ticket_rejects_new_comments(self):
        ticket = Ticket.objects.create(
            organization=self.customer.organization,
            customer=self.customer,
            sales_order=self.order,
            subject="Closed ticket",
            description="Already closed.",
            status=Ticket.Status.CLOSED,
            created_by=self.support_user,
        )
        response = self.client.post(
            f"/api/v1/helpdesk/tickets/{ticket.pk}/comments/",
            {"body": "This should be rejected."},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(ticket.comments.count(), 0)

    def test_non_support_cannot_change_ticket_status(self):
        ticket = Ticket.objects.create(
            organization=self.customer.organization,
            customer=self.customer,
            subject="Access check",
            description="Role permission test.",
            created_by=self.support_user,
        )
        sales_user = make_user("helpdesk_sales_test", "sales")
        self.client.force_authenticate(sales_user)
        response = self.client.patch(
            f"/api/v1/helpdesk/tickets/{ticket.pk}/status/",
            {"status": Ticket.Status.IN_PROGRESS},
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Ticket.Status.OPEN)

    def test_company_cannot_read_or_comment_on_another_companies_ticket(self):
        ticket = Ticket.objects.create(
            organization=self.customer.organization,
            customer=self.customer,
            subject="Company A ticket",
            description="Private support case.",
            created_by=self.support_user,
        )
        other_organization = Organization.objects.create(
            name="Isolated Support Company",
            slug="isolated-support-company",
        )
        other_user = make_user_in_organization(
            "isolated_support_user",
            "support",
            other_organization,
        )
        self.client.force_authenticate(other_user)

        listing = self.client.get("/api/v1/helpdesk/tickets/")
        detail = self.client.get(f"/api/v1/helpdesk/tickets/{ticket.pk}/")
        comment = self.client.post(
            f"/api/v1/helpdesk/tickets/{ticket.pk}/comments/",
            {"body": "Cross-company comment"},
            format="json",
        )
        foreign_customer = self.client.post(
            "/api/v1/helpdesk/tickets/",
            {
                "customer_id": self.customer.pk,
                "subject": "Cross-company create",
                "description": "Should not be accepted.",
            },
            format="json",
        )

        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.data["count"], 0)
        self.assertEqual(detail.status_code, 404)
        self.assertEqual(comment.status_code, 404)
        self.assertEqual(foreign_customer.status_code, 400)
