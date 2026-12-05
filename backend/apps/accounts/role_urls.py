from django.urls import path
from rest_framework.routers import DefaultRouter

from .roles import PermissionListView, RoleViewSet

router = DefaultRouter()
router.register("roles", RoleViewSet, basename="role")
urlpatterns = [path("role-permissions/", PermissionListView.as_view())] + router.urls
