from django.urls import path

from . import views_settings

urlpatterns = [
    path("", views_settings.tokens_page, name="api_tokens"),
    path("<int:pk>/revoke/", views_settings.token_revoke, name="api_token_revoke"),
]
