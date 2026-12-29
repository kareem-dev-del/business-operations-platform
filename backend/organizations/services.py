import hashlib
import secrets
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from audit.services import record_event

from .models import Membership, OrganizationInvitation


@transaction.atomic
def update_membership(*, organization, membership_id, actor, changes):
    membership = Membership.objects.select_for_update().get(
        pk=membership_id,
        organization=organization,
    )
    if membership.role == Membership.Role.OWNER:
        raise ValidationError({"membership": "The organization owner membership cannot be changed here."})

    previous_role = membership.role
    previous_is_active = membership.is_active
    for field, value in changes.items():
        setattr(membership, field, value)
    membership.save(update_fields=[*changes.keys()])

    record_event(
        organization=organization,
        action="organization.membership_updated",
        entity_type="membership",
        entity_id=membership.pk,
        summary=f"Membership {membership.pk} was updated by the organization owner.",
        actor=actor,
        metadata={
            "user_id": membership.user_id,
            "previous_role": previous_role,
            "role": membership.role,
            "previous_is_active": previous_is_active,
            "is_active": membership.is_active,
        },
    )
    return membership


@transaction.atomic
def create_invitation(*, organization, actor, email, role):
    email = email.strip().lower()
    User = get_user_model()

    existing_user = User.objects.filter(email__iexact=email).first()
    if existing_user and Membership.objects.filter(
        organization=organization,
        user=existing_user,
        is_active=True,
    ).exists():
        raise ValidationError({"email": "This user is already an active member of the company."})

    now = timezone.now()
    OrganizationInvitation.objects.filter(
        organization=organization,
        email__iexact=email,
        accepted_at__isnull=True,
        revoked_at__isnull=True,
        expires_at__lte=now,
    ).update(revoked_at=now)
    if OrganizationInvitation.objects.filter(
        organization=organization,
        email__iexact=email,
        accepted_at__isnull=True,
        revoked_at__isnull=True,
    ).exists():
        raise ValidationError({"email": "An active invitation already exists for this email."})

    raw_token = secrets.token_urlsafe(32)
    invitation = OrganizationInvitation.objects.create(
        organization=organization,
        email=email,
        role=role,
        token_hash=hashlib.sha256(raw_token.encode("utf-8")).hexdigest(),
        invited_by=actor,
        expires_at=now + timedelta(days=7),
    )
    record_event(
        organization=organization,
        action="organization.invitation_created",
        entity_type="organization_invitation",
        entity_id=invitation.pk,
        summary=f"An invitation was created for {email}.",
        actor=actor,
        metadata={"email": email, "role": role, "expires_at": invitation.expires_at.isoformat()},
    )
    return invitation, raw_token


@transaction.atomic
def accept_invitation(*, token, authenticated_user=None, username=None, password=None):
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    invitation = OrganizationInvitation.objects.select_for_update().select_related(
        "organization"
    ).filter(token_hash=token_hash).first()
    if invitation is None:
        raise ValidationError({"token": "This invitation is invalid."})
    if invitation.status != "pending":
        raise ValidationError({"token": f"This invitation is {invitation.status}."})

    User = get_user_model()
    user = authenticated_user
    if user is not None:
        if (user.email or "").strip().lower() != invitation.email:
            raise ValidationError({"token": "Sign in with the email address this invitation was sent to."})
    else:
        existing_user = User.objects.filter(email__iexact=invitation.email).first()
        if existing_user:
            raise ValidationError({"token": "An account already uses this email. Sign in and accept the invitation."})
        user = User(**{User.USERNAME_FIELD: username, "email": invitation.email})
        user.set_password(password)
        user.save()

    membership, created = Membership.objects.get_or_create(
        organization=invitation.organization,
        user=user,
        defaults={"role": invitation.role, "is_active": True},
    )
    if not created:
        if membership.is_active:
            raise ValidationError({"token": "This user is already an active member of the company."})
        membership.role = invitation.role
        membership.is_active = True
        membership.save(update_fields=["role", "is_active"])

    now = timezone.now()
    invitation.accepted_at = now
    invitation.accepted_by = user
    invitation.save(update_fields=["accepted_at", "accepted_by"])
    record_event(
        organization=invitation.organization,
        action="organization.invitation_accepted",
        entity_type="organization_invitation",
        entity_id=invitation.pk,
        summary=f"{invitation.email} accepted an organization invitation.",
        actor=user,
        metadata={"email": invitation.email, "role": invitation.role, "membership_id": membership.pk},
    )
    return membership


@transaction.atomic
def revoke_invitation(*, organization, invitation_id, actor):
    invitation = OrganizationInvitation.objects.select_for_update().filter(
        organization=organization,
        pk=invitation_id,
    ).first()
    if invitation is None:
        return None
    if invitation.status != "pending":
        raise ValidationError({"invitation": f"Only pending invitations can be revoked; this one is {invitation.status}."})

    invitation.revoked_at = timezone.now()
    invitation.save(update_fields=["revoked_at"])
    record_event(
        organization=organization,
        action="organization.invitation_revoked",
        entity_type="organization_invitation",
        entity_id=invitation.pk,
        summary=f"The invitation for {invitation.email} was revoked.",
        actor=actor,
        metadata={"email": invitation.email, "role": invitation.role},
    )
    return invitation
