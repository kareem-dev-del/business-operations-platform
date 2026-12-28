from .models import Membership, Organization


def resolve_membership(request):
    """Resolve the active tenant membership for this API request.

    Users with one active membership need no extra header. Users with more than
    one choose a membership using X-Organization-ID; the header is accepted
    only when that active membership belongs to the authenticated user.
    """
    if hasattr(request, "membership"):
        return request.membership

    request.membership = None
    request.organization = None
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return None

    memberships = Membership.objects.select_related("organization").filter(
        user=user,
        is_active=True,
        organization__status=Organization.Status.ACTIVE,
    )
    organization_id = request.headers.get("X-Organization-ID")
    if organization_id:
        membership = memberships.filter(organization_id=organization_id).first()
    else:
        candidates = list(memberships[:2])
        membership = candidates[0] if len(candidates) == 1 else None

    if membership:
        request.membership = membership
        request.organization = membership.organization
    return membership
