from django.urls import path

from .views import TicketCommentCreateView, TicketDetailView, TicketListCreateView, TicketStatusUpdateView

urlpatterns = [
    path("tickets/", TicketListCreateView.as_view(), name="ticket-list-create"),
    path("tickets/<int:pk>/", TicketDetailView.as_view(), name="ticket-detail"),
    path("tickets/<int:pk>/status/", TicketStatusUpdateView.as_view(), name="ticket-status-update"),
    path("tickets/<int:pk>/comments/", TicketCommentCreateView.as_view(), name="ticket-comment-create"),
]
