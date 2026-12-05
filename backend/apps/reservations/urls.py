from django.urls import path
from rest_framework.routers import DefaultRouter

from .groups import GroupViewSet
from .online import (MyBookingCancelView, MyBookingChangeQuoteView, MyBookingChangeView, MyBookingsView,
                     OnlineBookingView, OnlineQuoteView)
from .views import GuestViewSet, PublicAvailabilityView, ReservationViewSet

router = DefaultRouter()
router.register("guests", GuestViewSet, basename="guest")
router.register("groups", GroupViewSet, basename="group")
router.register("reservations", ReservationViewSet, basename="reservation")
urlpatterns = [
    path("public/hotels/<slug:slug>/availability/", PublicAvailabilityView.as_view()),
    path("public/hotels/<slug:slug>/bookings/", OnlineBookingView.as_view()),
    path("public/hotels/<slug:slug>/quote/", OnlineQuoteView.as_view()),
    path("my/bookings/", MyBookingsView.as_view()),
    path("my/bookings/<uuid:pk>/cancel/", MyBookingCancelView.as_view()),
    path("my/bookings/<uuid:pk>/change-quote/", MyBookingChangeQuoteView.as_view()),
    path("my/bookings/<uuid:pk>/change/", MyBookingChangeView.as_view()),
] + router.urls
