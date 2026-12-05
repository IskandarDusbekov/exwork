from django.urls import path

from . import views

urlpatterns = [
    path("start/", views.tg_start, name="tg_start"),
    path("poll/", views.tg_poll, name="tg_poll"),
    path("new/", views.tg_new, name="tg_new"),
    path("settings/", views.tg_settings, name="tg_settings"),
    path("hook/", views.tg_hook, name="tg_hook"),
]
