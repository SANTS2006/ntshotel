from django.urls import path
from rest_framework.routers import DefaultRouter

from apps.notifications import views as notification_views

from . import privacy, views

router = DefaultRouter()
router.register("lost-items", views.LostItemViewSet, basename="lost-item")
router.register("complaints", views.ComplaintViewSet, basename="complaint")
router.register("erasure-requests", privacy.ErasureViewSet, basename="erasure-request")
router.register("notifications", views.NotificationViewSet, basename="notification")
urlpatterns = [
    path("my/complaints/", views.MyComplaintsView.as_view()),
    path("my/data/", privacy.MyDataView.as_view()),
    path("my/data/erasure/", privacy.MyErasureView.as_view()),
    path("guests/<uuid:pk>/data/", privacy.GuestDataView.as_view()),
    path("privacy/retention-preview/", privacy.RetentionPreviewView.as_view()),
    # before the router, which would otherwise read these as a notification id
    path("notifications/preferences/", notification_views.PreferencesView.as_view()),
    path("notifications/phone-code/", notification_views.PhoneCodeView.as_view()),
    path("notifications/phone-verify/", notification_views.PhoneVerifyView.as_view()),
] + router.urls
