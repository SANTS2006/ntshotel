from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("shifts", views.ShiftViewSet, basename="shift")
router.register("sale-payments", views.SalePaymentViewSet, basename="sale-payment")
urlpatterns = router.urls
