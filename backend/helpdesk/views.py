from access_control.permissions import HasRoleAccess, Role
from django.core.exceptions import ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import generics, permissions, serializers, status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView
from organizations.scoping import OrganizationQuerysetMixin

from .models import Ticket
from .serializers import (
    TicketCommentCreateSerializer,
    TicketCommentReadSerializer,
    TicketCreateSerializer,
    TicketReadSerializer,
    TicketStatusUpdateSerializer,
)
from .services import add_ticket_comment, change_ticket_status


class TicketListCreateView(generics.ListCreateAPIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "POST": {Role.SUPPORT, Role.SALES, Role.MANAGER},
        "GET": {Role.SUPPORT, Role.SALES, Role.MANAGER},
    }
    search_fields = ["subject", "description", "customer__full_name"]
    ordering_fields = ["created_at", "updated_at", "priority", "status"]

    def get_queryset(self):
        queryset = Ticket.objects.select_related(
            "customer", "sales_order", "created_by", "assigned_to"
        ).prefetch_related("comments__author").filter(
            organization=self.request.organization
        )
        status_value = self.request.query_params.get("status")
        if status_value in Ticket.Status.values:
            queryset = queryset.filter(status=status_value)
        priority = self.request.query_params.get("priority")
        if priority in Ticket.Priority.values:
            queryset = queryset.filter(priority=priority)
        return queryset

    def get_serializer_class(self):
        return TicketCreateSerializer if self.request.method == "POST" else TicketReadSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ticket = serializer.save()
        ticket = self.get_queryset().get(pk=ticket.pk)
        return Response(TicketReadSerializer(ticket).data, status=status.HTTP_201_CREATED)


class TicketDetailView(OrganizationQuerysetMixin, generics.RetrieveAPIView):
    queryset = Ticket.objects.select_related(
        "customer", "sales_order", "created_by", "assigned_to"
    ).prefetch_related("comments__author")
    serializer_class = TicketReadSerializer
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "GET": {Role.SUPPORT, Role.SALES, Role.MANAGER},
    }


class TicketStatusUpdateView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "PATCH": {Role.SUPPORT, Role.MANAGER},
    }

    @extend_schema(request=TicketStatusUpdateSerializer, responses={status.HTTP_200_OK: TicketReadSerializer})
    def patch(self, request, pk):
        serializer = TicketStatusUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            ticket = change_ticket_status(
                organization=request.organization,
                ticket_id=pk,
                new_status=serializer.validated_data["status"],
                user=request.user,
            )
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc
        except Ticket.DoesNotExist as exc:
            raise NotFound("Ticket not found.") from exc
        ticket = Ticket.objects.select_related(
            "customer", "sales_order", "created_by", "assigned_to"
        ).prefetch_related("comments__author").get(
            pk=ticket.pk, organization=request.organization
        )
        return Response(TicketReadSerializer(ticket).data)


class TicketCommentCreateView(APIView):
    permission_classes = [HasRoleAccess]
    role_permissions = {
        "POST": {Role.SUPPORT, Role.SALES, Role.MANAGER},
    }

    @extend_schema(request=TicketCommentCreateSerializer, responses={status.HTTP_201_CREATED: TicketCommentReadSerializer})
    def post(self, request, pk):
        serializer = TicketCommentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        get_object_or_404(Ticket, pk=pk, organization=request.organization)
        try:
            comment = add_ticket_comment(
                organization=request.organization,
                ticket_id=pk,
                body=serializer.validated_data["body"],
                author=request.user,
            )
        except DjangoValidationError as exc:
            detail = getattr(exc, "message_dict", {"detail": exc.messages})
            raise serializers.ValidationError(detail) from exc
        return Response(TicketCommentReadSerializer(comment).data, status=status.HTTP_201_CREATED)
