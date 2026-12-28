from drf_spectacular.utils import extend_schema
from rest_framework import permissions, serializers, status
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from .models import Membership
from .serializers import OrganizationRegistrationSerializer


class OrganizationRegistrationResponseSerializer(serializers.Serializer):
    organization_id = serializers.IntegerField()
    company_name = serializers.CharField()
    organization_slug = serializers.CharField()
    user_id = serializers.IntegerField()
    username = serializers.CharField()
    role = serializers.ChoiceField(choices=Membership.Role.choices)


class OrganizationRegistrationView(APIView):
    permission_classes = [permissions.AllowAny]
    throttle_classes = [AnonRateThrottle]

    @extend_schema(
        request=OrganizationRegistrationSerializer,
        responses={status.HTTP_201_CREATED: OrganizationRegistrationResponseSerializer},
        description=(
            "Create a company workspace and its first owner account. "
            "The owner role is assigned by the server."
        ),
    )
    def post(self, request):
        serializer = OrganizationRegistrationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        membership = user.organization_memberships.select_related("organization").get()
        return Response(
            {
                "organization_id": membership.organization_id,
                "company_name": membership.organization.name,
                "organization_slug": membership.organization.slug,
                "user_id": user.pk,
                "username": user.get_username(),
                "role": membership.role,
            },
            status=status.HTTP_201_CREATED,
        )
