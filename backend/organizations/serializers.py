from uuid import uuid4

from django.contrib.auth import get_user_model, password_validation
from django.db import transaction
from django.utils.text import slugify
from rest_framework import serializers

from .models import Membership, Organization, OrganizationInvitation


class OrganizationRegistrationSerializer(serializers.Serializer):
    company_name = serializers.CharField(max_length=150, trim_whitespace=True)
    username = serializers.CharField(max_length=150, trim_whitespace=True)
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    password_confirm = serializers.CharField(write_only=True, trim_whitespace=False)

    def validate_username(self, value):
        User = get_user_model()
        if User.objects.filter(**{User.USERNAME_FIELD: value}).exists():
            raise serializers.ValidationError("An account with this username already exists.")
        return value

    def validate(self, attrs):
        if attrs["password"] != attrs["password_confirm"]:
            raise serializers.ValidationError(
                {"password_confirm": "The passwords do not match."}
            )
        User = get_user_model()
        password_validation.validate_password(
            attrs["password"],
            user=User(**{User.USERNAME_FIELD: attrs["username"], "email": attrs["email"]}),
        )
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        User = get_user_model()
        company_name = validated_data["company_name"]
        username = validated_data["username"]
        email = validated_data["email"].strip().lower()
        password = validated_data["password"]

        user = User(**{User.USERNAME_FIELD: username, "email": email})
        user.set_password(password)
        user.save()

        slug_prefix = slugify(company_name)[:141] or "company"
        organization = Organization.objects.create(
            name=company_name,
            slug=f"{slug_prefix}-{uuid4().hex[:8]}",
        )
        Membership.objects.create(
            organization=organization,
            user=user,
            role=Membership.Role.OWNER,
        )
        return user


class MembershipReadSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username", read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)

    class Meta:
        model = Membership
        fields = ["id", "user_id", "username", "email", "role", "is_active", "joined_at"]
        read_only_fields = fields


class MembershipUpdateSerializer(serializers.ModelSerializer):
    role = serializers.ChoiceField(
        choices=[
            (Membership.Role.MANAGER, "Manager"),
            (Membership.Role.SALES, "Sales"),
            (Membership.Role.INVENTORY, "Inventory"),
            (Membership.Role.FINANCE, "Finance"),
            (Membership.Role.SUPPORT, "Support"),
        ],
        required=False,
    )
    is_active = serializers.BooleanField(required=False)

    class Meta:
        model = Membership
        fields = ["role", "is_active"]

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Provide a role or active state to update.")
        return attrs


class OrganizationInvitationCreateSerializer(serializers.Serializer):
    email = serializers.EmailField()
    role = serializers.ChoiceField(
        choices=[
            (Membership.Role.MANAGER, "Manager"),
            (Membership.Role.SALES, "Sales"),
            (Membership.Role.INVENTORY, "Inventory"),
            (Membership.Role.FINANCE, "Finance"),
            (Membership.Role.SUPPORT, "Support"),
        ]
    )

    def validate_email(self, value):
        return value.strip().lower()


class OrganizationInvitationReadSerializer(serializers.ModelSerializer):
    status = serializers.CharField(read_only=True)
    invited_by_username = serializers.CharField(
        source="invited_by.username",
        read_only=True,
        allow_null=True,
    )

    class Meta:
        model = OrganizationInvitation
        fields = [
            "id",
            "email",
            "role",
            "status",
            "invited_by_username",
            "created_at",
            "expires_at",
            "accepted_at",
            "revoked_at",
        ]
        read_only_fields = fields


class OrganizationInvitationCreatedSerializer(OrganizationInvitationReadSerializer):
    token = serializers.CharField(read_only=True)

    class Meta(OrganizationInvitationReadSerializer.Meta):
        fields = [*OrganizationInvitationReadSerializer.Meta.fields, "token"]
        read_only_fields = fields


class OrganizationInvitationAcceptSerializer(serializers.Serializer):
    token = serializers.CharField(trim_whitespace=True)
    username = serializers.CharField(max_length=150, required=False, trim_whitespace=True)
    password = serializers.CharField(
        write_only=True,
        required=False,
        trim_whitespace=False,
        style={"input_type": "password"},
    )
    password_confirm = serializers.CharField(
        write_only=True,
        required=False,
        trim_whitespace=False,
        style={"input_type": "password"},
    )

    def validate(self, attrs):
        request = self.context["request"]
        if request.user and request.user.is_authenticated:
            if "username" in attrs or "password" in attrs or "password_confirm" in attrs:
                raise serializers.ValidationError(
                    "When signed in, send only the invitation token."
                )
            return attrs

        required_fields = ["username", "password", "password_confirm"]
        missing = [field for field in required_fields if not attrs.get(field)]
        if missing:
            raise serializers.ValidationError(
                {field: "This field is required to create your account." for field in missing}
            )
        if attrs["password"] != attrs["password_confirm"]:
            raise serializers.ValidationError(
                {"password_confirm": "The passwords do not match."}
            )

        User = get_user_model()
        username = attrs["username"]
        if User.objects.filter(**{User.USERNAME_FIELD: username}).exists():
            raise serializers.ValidationError(
                {"username": "An account with this username already exists."}
            )
        if User.objects.filter(email__iexact=self._invited_email(attrs["token"])).exists():
            raise serializers.ValidationError(
                {"token": "An account already uses this email. Sign in and accept the invitation."}
            )
        password_validation.validate_password(
            attrs["password"],
            user=User(**{User.USERNAME_FIELD: username}),
        )
        return attrs

    @staticmethod
    def _invited_email(token):
        import hashlib

        invitation = OrganizationInvitation.objects.filter(
            token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest()
        ).only("email").first()
        return invitation.email if invitation else ""
