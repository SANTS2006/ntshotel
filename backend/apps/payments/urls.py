from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views
from .payout_views import RefundPayoutViewSet
from .withdrawal_views import WithdrawalViewSet

router = DefaultRouter()
router.register("withdrawals", WithdrawalViewSet, basename="withdrawal")
router.register("refund-payouts", RefundPayoutViewSet, basename="refund-payout")
router.register("payments", views.PaymentViewSet, basename="payment")
router.register("invoices", views.InvoiceViewSet, basename="invoice")
urlpatterns = [
    path("payments/monime/return/<str:reference>/", views.MonimeReturnView.as_view()),
    path("webhooks/monime/", views.MonimeWebhookView.as_view()),
    path("webhooks/monime/<slug:slug>/", views.HotelMonimeWebhookView.as_view()),
    path("my/bookings/<uuid:pk>/pay/", views.PayMyBookingView.as_view()),
    path("my/receipts/", views.MyReceiptListView.as_view()),
    path("my/bookings/<uuid:pk>/invoice/", views.MyInvoiceView.as_view()),
    path("reservations/<uuid:pk>/invoice/", views.InvoiceView.as_view()),
    path("my/receipts/<uuid:pk>/", views.MyReceiptView.as_view()),
] + router.urls
