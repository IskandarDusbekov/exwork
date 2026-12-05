from django.urls import path

from . import views

app_name = "muhandis"

urlpatterns = [
    path("", views.index, name="index"),
    path("send/", views.send, name="send"),
    path("c/<uuid:chat_id>/", views.chat_page, name="chat"),
    path("c/<uuid:chat_id>/delete/", views.chat_delete, name="delete"),
]
