from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("platform/backups", views.BackupViewSet, basename="backup")
urlpatterns = router.urls
