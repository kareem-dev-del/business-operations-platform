from uuid import uuid4

from django.contrib.auth import get_user_model, password_validation
from django.db import transaction
from django.utils.text import slugify
from rest_framework import serializers

from .models import Membership, Organization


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
