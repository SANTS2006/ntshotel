from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import FolioViewSet, StayViewSet, TodayView

router = DefaultRouter()
router.register("stays", StayViewSet, basename="stay")
router.register("folios", FolioViewSet, basename="folio")
urlpatterns = [path("frontdesk/today/", TodayView.as_view())] + router.urls
