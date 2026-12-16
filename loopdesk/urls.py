from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path

from core.ops import loop_tick


def healthz(request):
    return JsonResponse({"status": "ok"})


urlpatterns = [
    path("admin/", admin.site.urls),
    path("healthz", healthz),
    path("internal/loop", loop_tick),
    path("api/", include("tickets.urls")),
    path("api/", include("knowledge.urls")),
]
