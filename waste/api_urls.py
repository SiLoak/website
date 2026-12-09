from django.urls import path

from . import api_views

app_name = "waste_api"

urlpatterns = [
    path("types/", api_views.waste_type_list, name="waste_type_list"),
    path("types/<int:pk>/", api_views.waste_type_detail, name="waste_type_detail"),
    path(
        "collection-points/",
        api_views.collection_point_list,
        name="collection_point_list",
    ),
    path("submissions/", api_views.submission_list, name="submission_list"),
    path(
        "submissions/history/",
        api_views.submission_history,
        name="submission_history",
    ),
    path(
        "submissions/<int:pk>/",
        api_views.submission_detail,
        name="submission_detail",
    ),
]
