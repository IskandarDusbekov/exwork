from django.urls import path

from . import views

urlpatterns = [
    path("ping", views.ping, name="api_ping"),
    path("me", views.me, name="api_me"),
]
