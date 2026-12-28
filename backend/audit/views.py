from rest_framework import generics

from access_control.permissions import HasRoleAccess, Role

from .models import AuditEvent
from .serializers import AuditEventSerializer


class AuditEventListView(generics.ListAPIView):
    serializer_class = AuditEventSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {"GET": {Role.MANAGER}}

    def get_queryset(self):
        queryset = AuditEvent.objects.filter(
            organization=self.request.organization
        ).select_related("actor")
        for parameter in ("action", "entity_type", "entity_id", "actor_username"):
            value = self.request.query_params.get(parameter)
            if value:
                queryset = queryset.filter(**{parameter: value})
        return queryset
