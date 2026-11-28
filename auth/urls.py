from django.urls import path
from . import views

urlpatterns = [
    path("", views.auth_page, name="auth_page"),
    path("google/login/", views.google_login, name="google_login"),
    path("google/callback/", views.google_callback, name="google_callback"),
    path("complete-profile/", views.complete_profile, name="complete_profile"),
    path("logout/", views.logout_view, name="logout"),
    path("api/me/", views.api_me, name="api_me"),
    path("api/token/", views.api_token, name="api_token"),
    path("api/phone/", views.api_phone, name="api_phone"),
    path("api/profile/", views.api_profile, name="api_profile"),
    path("api/logout/", views.api_logout, name="api_logout"),
]
