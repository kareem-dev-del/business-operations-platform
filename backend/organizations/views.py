from drf_spectacular.utils import extend_schema
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import generics, permissions, serializers, status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from .models import Membership
from .permissions import IsOrganizationOwner
from .serializers import (
    MembershipReadSerializer,
    MembershipUpdateSerializer,
    OrganizationInvitationAcceptSerializer,
    OrganizationInvitationCreatedSerializer,
    OrganizationInvitationCreateSerializer,
    OrganizationInvitationReadSerializer,
    OrganizationRegistrationSerializer,
)
from .services import accept_invitation, create_invitation, revoke_invitation, update_membership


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


class OrganizationMemberListView(generics.ListAPIView):
    serializer_class = MembershipReadSerializer
    permission_classes = [IsOrganizationOwner]

    def get_queryset(self):
        return Membership.objects.filter(
            organization=self.request.organization,
        ).select_related("user")


class OrganizationMemberDetailView(generics.RetrieveUpdateAPIView):
    http_method_names = ["get", "patch", "head", "options"]
    permission_classes = [IsOrganizationOwner]
    queryset = Membership.objects.select_related("user")

    def get_queryset(self):
        return super().get_queryset().filter(organization=self.request.organization)

    def get_serializer_class(self):
        if self.request.method in {"PATCH", "PUT"}:
            return MembershipUpdateSerializer
        return MembershipReadSerializer

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        membership = self.get_object()
        input_serializer = MembershipUpdateSerializer(
            data=request.data,
            partial=request.method == "PATCH",
        )
        input_serializer.is_valid(raise_exception=True)
        try:
            membership = update_membership(
                organization=request.organization,
                membership_id=membership.pk,
                actor=request.user,
                changes=input_serializer.validated_data,
            )
        except Membership.DoesNotExist as exc:
            raise NotFound("Membership not found.") from exc
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc
        return Response(MembershipReadSerializer(membership).data)


class OrganizationInvitationListCreateView(APIView):
    permission_classes = [IsOrganizationOwner]

    @extend_schema(responses=OrganizationInvitationReadSerializer(many=True))
    def get(self, request):
        invitations = request.organization.invitations.select_related("invited_by").all()
        return Response(OrganizationInvitationReadSerializer(invitations, many=True).data)

    @extend_schema(
        request=OrganizationInvitationCreateSerializer,
        responses={status.HTTP_201_CREATED: OrganizationInvitationCreatedSerializer},
        description=(
            "Create a seven-day, single-use invitation. The raw token is returned once "
            "so it can be shared with the invited person; only its hash is stored."
        ),
    )
    def post(self, request):
        input_serializer = OrganizationInvitationCreateSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        try:
            invitation, token = create_invitation(
                organization=request.organization,
                actor=request.user,
                **input_serializer.validated_data,
            )
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc
        response_data = OrganizationInvitationReadSerializer(invitation).data
        response_data["token"] = token
        return Response(response_data, status=status.HTTP_201_CREATED)


class OrganizationInvitationRevokeView(APIView):
    permission_classes = [IsOrganizationOwner]

    @extend_schema(
        request=None,
        responses={status.HTTP_200_OK: OrganizationInvitationReadSerializer},
    )
    def post(self, request, pk):
        try:
            invitation = revoke_invitation(
                organization=request.organization,
                invitation_id=pk,
                actor=request.user,
            )
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc
        if invitation is None:
            raise NotFound("Invitation not found.")
        return Response(OrganizationInvitationReadSerializer(invitation).data)


class OrganizationInvitationAcceptView(APIView):
    permission_classes = [permissions.AllowAny]
    throttle_classes = [AnonRateThrottle]

    @extend_schema(
        request=OrganizationInvitationAcceptSerializer,
        responses={status.HTTP_200_OK: MembershipReadSerializer},
        description=(
            "Accept an invitation. An existing user must be signed in with the invited email. "
            "A new user can create an account by also providing username and password fields."
        ),
    )
    def post(self, request):
        input_serializer = OrganizationInvitationAcceptSerializer(
            data=request.data,
            context={"request": request},
        )
        input_serializer.is_valid(raise_exception=True)
        try:
            membership = accept_invitation(
                token=input_serializer.validated_data["token"],
                authenticated_user=request.user if request.user.is_authenticated else None,
                username=input_serializer.validated_data.get("username"),
                password=input_serializer.validated_data.get("password"),
            )
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc
        return Response(MembershipReadSerializer(membership).data)
