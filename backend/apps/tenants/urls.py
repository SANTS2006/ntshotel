from django.urls import path
from rest_framework.routers import DefaultRouter

from . import analytics, billing_views, records, health, messages, pwa, website
from .views import BranchViewSet, DeletedTenantViewSet, DepartmentViewSet, HotelPolicyView, HotelSettingsView, PublicTenantView, TenantViewSet

router = DefaultRouter()
router.register("tenants", TenantViewSet, basename="tenant")
router.register("platform/deleted-hotels", DeletedTenantViewSet, basename="deleted-tenant")
router.register("branches", BranchViewSet, basename="branch")
router.register("departments", DepartmentViewSet, basename="department")
router.register("website-photos", website.HotelPhotoViewSet, basename="website-photo")
router.register("contact-messages", messages.HotelContact, basename="contact-message")
router.register("feedback", messages.HotelFeedback, basename="feedback")
router.register("platform/plans", billing_views.PlanViewSet, basename="platform-plan")
router.register("platform/subscriptions", billing_views.SubscriptionViewSet, basename="platform-subscription")
router.register("platform/subscription-payments", billing_views.PaymentViewSet, basename="platform-subscription-payment")
router.register("platform/withdrawals", billing_views.PlatformWithdrawalViewSet, basename="platform-withdrawal")
router.register("platform/admins", billing_views.PlatformAdminViewSet, basename="platform-admin")
router.register("platform/billing-invoices", billing_views.BillViewSet, basename="platform-billing-invoice")
router.register("platform/contact-messages", messages.PlatformContact, basename="platform-contact-message")
router.register("platform/feedback", messages.PlatformFeedback, basename="platform-feedback")

urlpatterns = [path("platform/records/modules/", records.ModulesView.as_view()),
               path("platform/records/removals/", records.RemovalsView.as_view()),
               path("platform/records/", records.RecordsView.as_view()),
               path("platform/records/<slug:module>/<uuid:pk>/", records.RecordView.as_view()),
               path("platform/records/<slug:module>/<uuid:pk>/remove/", records.RemoveView.as_view()),
               path("platform/records/<slug:module>/<uuid:pk>/restore/", records.RestoreView.as_view()),
               path("platform/analytics/", analytics.AnalyticsView.as_view()),
               path("platform/billing/run/", billing_views.RunCycleView.as_view()),
               path("hotel/billing/", billing_views.HotelBillingView.as_view()),
               path("hotel/billing/invoices/<uuid:pk>/pdf/", billing_views.HotelInvoicePdfView.as_view()),
               path("hotel/billing/plans/", billing_views.HotelPlansView.as_view()),
               path("hotel/billing/cycle/", billing_views.HotelCycleView.as_view()),
               path("hotel/billing/invoices/<uuid:pk>/pay/", billing_views.HotelInvoicePayView.as_view()),
               path("hotel/billing/invoices/<uuid:pk>/verify/", billing_views.HotelInvoiceVerifyView.as_view()),
               path("public/hotels/<slug:slug>/", PublicTenantView.as_view()), path("hotel/policies/", HotelPolicyView.as_view()),
               path("hotel/settings/", HotelSettingsView.as_view()),
               path("hotel/website/", website.WebsiteContentView.as_view()),
               path("public/platform/", website.PublicPlatformView.as_view()),
               path("platform/health/", health.HealthView.as_view()),
               path("public/hotels/<slug:slug>/manifest/", pwa.HotelManifestView.as_view()),
               path("public/hotels/<slug:slug>/icon.png", pwa.HotelIconView.as_view()),
               path("public/platform/contact/", messages.SubmitView.as_view()),
               path("public/platform/feedback/", messages.FeedbackSubmitView.as_view()),
               path("public/hotels/<slug:slug>/contact/", messages.SubmitView.as_view()),
               path("public/hotels/<slug:slug>/feedback/", messages.FeedbackSubmitView.as_view()),
               path("public/platform/pages/<slug:key>/", website.PublicPlatformPageView.as_view()),
               path("platform/pages/<slug:key>/", website.PlatformPageView.as_view()),
               path("public/hotels/<slug:slug>/website/", website.PublicWebsiteView.as_view()),
               path("public/hotels/<slug:slug>/rooms/", website.PublicRoomsView.as_view()),
               path("public/hotels/<slug:slug>/rooms/<uuid:pk>/", website.PublicRoomView.as_view())] + router.urls
