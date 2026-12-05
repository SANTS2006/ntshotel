from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("salaries", views.SalaryViewSet, basename="salary")
router.register("payroll-periods", views.PeriodViewSet, basename="payroll-period")
router.register("payslips", views.PayslipViewSet, basename="payslip")
urlpatterns = [
    path("my/salary/", views.MySalaryView.as_view()),
    path("my/payslips/<uuid:pk>/pdf/", views.MyPayslipPdfView.as_view()),
] + router.urls
