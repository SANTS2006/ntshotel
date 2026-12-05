from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("staff", views.StaffViewSet, basename="staff")
router.register("employees", views.EmployeeViewSet, basename="employee")
router.register("attendance", views.AttendanceViewSet, basename="attendance")
router.register("leave-requests", views.LeaveViewSet, basename="leave-request")
router.register("rota", views.RosterViewSet, basename="rota")
router.register("holidays", views.HolidayViewSet, basename="holiday")
router.register("performance-reviews", views.ReviewViewSet, basename="performance-review")
urlpatterns = [
    path("my/clock-in/", views.ClockView.as_view(), {"direction": "in"}),
    path("my/clock-out/", views.ClockView.as_view(), {"direction": "out"}),
    path("my/rota/", views.MyRosterView.as_view()),
    path("my/performance-reviews/", views.MyReviewsView.as_view()),
    path("my/performance-reviews/<uuid:pk>/acknowledge/", views.MyReviewAcknowledgeView.as_view()),
    path("my/leave-balance/", views.MyLeaveBalanceView.as_view()),
    path("my/leave/", views.MyLeaveView.as_view()),
    path("my/leave/<uuid:pk>/cancel/", views.MyLeaveCancelView.as_view()),
] + router.urls
