from django.contrib import admin

from .models import AgentRun, Draft


@admin.register(AgentRun)
class AgentRunAdmin(admin.ModelAdmin):
    list_display = ("id", "ticket", "status", "input_tokens", "output_tokens", "started_at")
    list_filter = ("status",)


@admin.register(Draft)
class DraftAdmin(admin.ModelAdmin):
    list_display = ("id", "ticket", "status", "confidence", "created_at")
    list_filter = ("status",)
