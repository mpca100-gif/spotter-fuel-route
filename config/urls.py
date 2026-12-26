from django.urls import path
from route_api.views import health, route_view
urlpatterns = [path("api/health/", health), path("api/route/", route_view)]
