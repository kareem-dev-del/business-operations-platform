class OrganizationQuerysetMixin:
    """Restrict a generic API view to the organization resolved by permission."""

    def get_queryset(self):
        queryset = super().get_queryset()
        organization = getattr(self.request, "organization", None)
        if organization is None:
            return queryset.none()
        return queryset.filter(organization=organization)

    def perform_create(self, serializer):
        serializer.save(organization=self.request.organization)
