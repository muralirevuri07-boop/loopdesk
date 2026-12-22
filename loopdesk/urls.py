from django.contrib import admin
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import include, path

from core.ops import loop_tick


def healthz(request):
    return JsonResponse({"status": "ok"})


def index(request):
    # Browsers get the dashboard; API clients (curl, scripts) get a JSON description.
    if "text/html" in request.headers.get("Accept", ""):
        return redirect("/app/")
    return JsonResponse(
        {
            "name": "LoopDesk",
            "description": "Multi-tenant AI support platform. Agents triage, retrieve, draft and decide.",
            "health": "/health",
            "api": "/api/ (requires an API key)",
            "dashboard": "/app/",
            "admin": "/admin/",
            "source": "https://github.com/muralirevuri07-boop/loopdesk",
        }
    )


urlpatterns = [
    path("", index),
    path("app/", include("dashboard.urls")),
    path("admin/", admin.site.urls),
    path("healthz", healthz),
    path("health", healthz),  # Cloud Run reserves /healthz at its front end
    path("internal/loop", loop_tick),
    path("api/", include("tickets.urls")),
    path("api/", include("knowledge.urls")),
]
