from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from audit.services import record_event

from .models import Customer, Lead


@transaction.atomic
def convert_lead_to_customer(*, organization, lead_id, user):
    """Convert a qualified lead once, keeping the lead and customer linked."""
    lead = Lead.objects.select_for_update().get(
        pk=lead_id,
        organization=organization,
    )

    # A repeated request returns the existing result rather than duplicating a customer.
    if lead.status == Lead.Status.CONVERTED:
        return lead, False

    if lead.status != Lead.Status.QUALIFIED:
        raise ValidationError(
            {"status": "Only a qualified lead can be converted into a customer."}
        )

    if not lead.phone:
        raise ValidationError(
            {"phone": "A phone number is required before creating a customer."}
        )

    customer = Customer.objects.create(
        organization=organization,
        full_name=lead.full_name,
        phone=lead.phone,
        email=lead.email,
    )
    lead.status = Lead.Status.CONVERTED
    lead.converted_customer = customer
    lead.converted_at = timezone.now()
    lead.save(update_fields=["status", "converted_customer", "converted_at", "updated_at"])

    record_event(
        organization=organization,
        action="lead.converted",
        entity_type="lead",
        entity_id=lead.pk,
        summary=f"Lead {lead.pk} was converted to customer {customer.pk}.",
        actor=user,
        metadata={"customer_id": customer.pk},
    )
    return lead, True
