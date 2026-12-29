from rest_framework.permissions import BasePermission

from .access import resolve_membership
from .models import Membership


class IsOrganizationOwner(BasePermission):
    message = "Only an organization owner can manage company memberships."

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        membership = resolve_membership(request)
        return membership is not None and membership.role == Membership.Role.OWNER
