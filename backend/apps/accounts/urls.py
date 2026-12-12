from django.urls import path

from . import customer_views, google, security, views

urlpatterns = [
    path("login/", views.LoginView.as_view()),
    path("refresh/", views.RefreshView.as_view()),
    path("logout/", views.LogoutView.as_view()),
    path("platform-access/", views.PlatformAccessView.as_view()),
    path("platform-access/check/", views.PlatformAccessCheckView.as_view()),
    path("change-password/", views.ChangePasswordView.as_view()),
    path("activate/", views.ActivateView.as_view()),
    path("me/", views.MeView.as_view()),
    path("me/avatar/", views.AvatarView.as_view()),
    path("switch-role/", views.SwitchRoleView.as_view()),
    path("logout-all/", security.LogoutAllView.as_view()),
    path("password-reset/", security.PasswordResetRequestView.as_view()),
    path("password-reset/confirm/", security.PasswordResetConfirmView.as_view()),
    path("mfa/setup/", security.MfaSetupView.as_view()),
    path("mfa/enable/", security.MfaEnableView.as_view()),
    path("mfa/disable/", security.MfaDisableView.as_view()),
    path("google/", google.GoogleLoginView.as_view()),
    path("google/config/", google.GoogleConfigView.as_view()),
    path("verify-email/", customer_views.VerifyEmailView.as_view()),
    path("resend-code/", customer_views.ResendCodeView.as_view()),
]

public_urlpatterns = [
    path("public/hotels/<slug:slug>/register/", customer_views.CustomerRegisterView.as_view()),
]
