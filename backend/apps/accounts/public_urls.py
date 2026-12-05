from django.urls import path

from . import customer_views

urlpatterns = [
    path("public/hotels/<slug:slug>/register/", customer_views.CustomerRegisterView.as_view()),
]
