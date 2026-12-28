from rest_framework.permissions import BasePermission

from organizations.access import resolve_membership


class Role:
    SALES = "sales"
    INVENTORY = "inventory"
    FINANCE = "finance"
    SUPPORT = "support"
    MANAGER = "manager"


class HasRoleAccess(BasePermission):
    """Authorize authenticated users using the role map declared by each API view."""

    message = "Your account does not have a role allowed to perform this action."

    def has_permission(self, request, view):
        if request.method.upper() == "OPTIONS":
            return True

        user = request.user
        if not user or not user.is_authenticated:
            return False
        membership = resolve_membership(request)
        if membership is None:
            self.message = "Your account has no active membership in the selected company."
            return False

        if membership.role == "owner":
            return True

        method = request.method.upper()
        if method == "HEAD":
            method = "GET"
        method_roles = getattr(view, "role_permissions", {})
        allowed_roles = method_roles.get(method, set())
        return bool(allowed_roles) and membership.role in allowed_roles
