from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("suppliers", views.SupplierViewSet, basename="supplier")
router.register("inventory-items", views.ItemViewSet, basename="inventory-item")
router.register("purchases", views.PurchaseViewSet, basename="purchase")
urlpatterns = router.urls
