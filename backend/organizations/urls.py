from django.urls import path

from .views import (
    OrganizationMemberDetailView,
    OrganizationMemberListView,
    OrganizationInvitationAcceptView,
    OrganizationInvitationListCreateView,
    OrganizationInvitationRevokeView,
    OrganizationRegistrationView,
)

urlpatterns = [
    path("register/", OrganizationRegistrationView.as_view(), name="organization-register"),
    path("members/", OrganizationMemberListView.as_view(), name="organization-member-list"),
    path("members/<int:pk>/", OrganizationMemberDetailView.as_view(), name="organization-member-detail"),
    path("invitations/", OrganizationInvitationListCreateView.as_view(), name="organization-invitation-list-create"),
    path("invitations/accept/", OrganizationInvitationAcceptView.as_view(), name="organization-invitation-accept"),
    path("invitations/<int:pk>/revoke/", OrganizationInvitationRevokeView.as_view(), name="organization-invitation-revoke"),
]
