from rest_framework.routers import DefaultRouter

from .views import AmenityViewSet, BedViewSet, RoomBlockViewSet, RoomCategoryViewSet, RoomViewSet

router = DefaultRouter()
router.register("amenities", AmenityViewSet, basename="amenity")
router.register("room-categories", RoomCategoryViewSet, basename="room-category")
router.register("rooms", RoomViewSet, basename="room")
router.register("beds", BedViewSet, basename="bed")
router.register("room-blocks", RoomBlockViewSet, basename="room-block")
urlpatterns = router.urls
