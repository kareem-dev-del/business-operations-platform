from django.urls import path

from .views import (
    CustomerDetailView,
    CustomerListCreateView,
    LeadConvertView,
    LeadDetailView,
    LeadListCreateView,
    LeadActivityListCreateView,
    ProductDetailView,
    ProductListCreateView,
)


urlpatterns = [
    path("leads/", LeadListCreateView.as_view(), name="lead-list-create"),
    path("leads/<int:pk>/convert/", LeadConvertView.as_view(), name="lead-convert"),
    path("leads/<int:pk>/activities/", LeadActivityListCreateView.as_view(), name="lead-activity-list-create"),
    path("leads/<int:pk>/", LeadDetailView.as_view(), name="lead-detail"),
    path("customers/", CustomerListCreateView.as_view(), name="customer-list-create"),
    path("customers/<int:pk>/", CustomerDetailView.as_view(), name="customer-detail"),
    path("products/", ProductListCreateView.as_view(), name="product-list-create"),
    path("products/<int:pk>/", ProductDetailView.as_view(), name="product-detail"),
]
