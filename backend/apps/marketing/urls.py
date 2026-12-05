from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("promotions", views.PromotionViewSet, basename="promotion")
router.register("reviews", views.ReviewViewSet, basename="review")
router.register("rate-rules", views.RateRuleViewSet, basename="rate-rule")
router.register("corporate-accounts", views.CorporateAccountViewSet, basename="corporate-account")
router.register("packages", views.PackageViewSet, basename="package")
urlpatterns = [
    path("my/reviews/", views.MyReviewsView.as_view()),
    path("public/hotels/<slug:slug>/offers/", views.PublicOffersView.as_view()),
    path("public/hotels/<slug:slug>/packages/", views.PublicPackagesView.as_view()),
    path("public/hotels/<slug:slug>/reviews/", views.PublicReviewsView.as_view()),
    path("public/hotels/<slug:slug>/reviews/<uuid:pk>/report/", views.ReportReviewView.as_view()),
] + router.urls
