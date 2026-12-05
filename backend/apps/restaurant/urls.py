from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("menu", views.MenuViewSet, basename="menu")
router.register("orders", views.OrderViewSet, basename="order")
urlpatterns = router.urls
