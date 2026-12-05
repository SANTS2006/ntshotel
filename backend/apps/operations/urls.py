from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("housekeeping", views.HousekeepingViewSet, basename="housekeeping")
router.register("maintenance", views.MaintenanceViewSet, basename="maintenance")
router.register("services", views.ServiceViewSet, basename="service")
router.register("service-requests", views.ServiceRequestViewSet, basename="service-request")
router.register("qr-codes", views.QRCodeViewSet, basename="qr-code")
urlpatterns = [
    path("public/qr/<str:token>/", views.QRPortalView.as_view()),
    path("public/qr/<str:token>/requests/", views.QRRequestView.as_view()),
    path("public/qr/<str:token>/requests/<uuid:pk>/", views.QRRequestStatusView.as_view()),
] + router.urls
