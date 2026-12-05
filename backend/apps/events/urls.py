from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("venues", views.VenueViewSet, basename="venue")
router.register("event-inquiries", views.InquiryViewSet, basename="event-inquiry")
router.register("events", views.EventViewSet, basename="event")
urlpatterns = [
    path("public/hotels/<slug:slug>/venues/", views.PublicVenuesView.as_view()),
    path("public/hotels/<slug:slug>/event-inquiries/", views.PublicInquiryView.as_view()),
] + router.urls
