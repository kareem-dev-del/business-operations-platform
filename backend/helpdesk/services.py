from django.core.exceptions import ValidationError
from audit.services import record_event
from django.db import transaction

from .models import Ticket, TicketComment


ALLOWED_STATUS_TRANSITIONS = {
    Ticket.Status.OPEN: {Ticket.Status.IN_PROGRESS, Ticket.Status.WAITING_CUSTOMER, Ticket.Status.RESOLVED, Ticket.Status.CLOSED},
    Ticket.Status.IN_PROGRESS: {Ticket.Status.WAITING_CUSTOMER, Ticket.Status.RESOLVED, Ticket.Status.CLOSED},
    Ticket.Status.WAITING_CUSTOMER: {Ticket.Status.IN_PROGRESS, Ticket.Status.RESOLVED, Ticket.Status.CLOSED},
    Ticket.Status.RESOLVED: {Ticket.Status.IN_PROGRESS, Ticket.Status.CLOSED},
    Ticket.Status.CLOSED: {Ticket.Status.IN_PROGRESS},
}


@transaction.atomic
def change_ticket_status(*, organization, ticket_id, new_status, user=None):
    ticket = Ticket.objects.select_for_update().get(
        pk=ticket_id,
        organization=organization,
    )
    old_status = ticket.status
    if new_status not in ALLOWED_STATUS_TRANSITIONS[ticket.status]:
        raise ValidationError({"status": f"Cannot move a ticket from {ticket.status} to {new_status}."})
    ticket.status = new_status
    ticket.save(update_fields=["status", "updated_at"])
    record_event(
        organization=organization,
        action="ticket.status_changed",
        entity_type="ticket",
        entity_id=ticket.pk,
        summary=f"Ticket {ticket.pk} status changed from {old_status} to {new_status}.",
        actor=user,
        metadata={"previous_status": old_status, "status": new_status},
    )
    return ticket


@transaction.atomic
def add_ticket_comment(*, organization, ticket_id, body, author):
    ticket = Ticket.objects.select_for_update().get(
        pk=ticket_id,
        organization=organization,
    )
    if ticket.status == Ticket.Status.CLOSED:
        raise ValidationError({"ticket": "A closed ticket cannot receive comments."})
    comment = TicketComment.objects.create(ticket=ticket, body=body, author=author)
    record_event(
        organization=organization,
        action="ticket.comment_added",
        entity_type="ticket",
        entity_id=ticket.pk,
        summary=f"A comment was added to ticket {ticket.pk}.",
        actor=author,
        metadata={"comment_id": comment.pk},
    )
    return comment
