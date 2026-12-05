from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views
from .expenses import AssetViewSet, ExpenseViewSet

router = DefaultRouter()
router.register("fixed-assets", AssetViewSet, basename="fixed-asset")
router.register("expenses", ExpenseViewSet, basename="expense")

urlpatterns = [path("dashboard/", views.DashboardView.as_view()), path("reports/", views.ReportListView.as_view()),
               path("reports/<slug:name>/", views.ReportView.as_view())] + router.urls
