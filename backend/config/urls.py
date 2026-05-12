from django.urls import path, include

urlpatterns = [
    path("api/trips/", include("apps.trips.urls")),
]
