from django.urls import path

from . import api_views

app_name = "wallet_api"

urlpatterns = [
    path("", api_views.wallet_detail, name="wallet_detail"),
    path("withdrawals/", api_views.withdrawal_create, name="withdrawal_create"),
    path("donations/", api_views.donation_create, name="donation_create"),
]
