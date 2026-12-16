from django.contrib import admin

from .models import KnowledgeDoc


@admin.register(KnowledgeDoc)
class KnowledgeDocAdmin(admin.ModelAdmin):
    list_display = ("title", "org", "status", "created_at")
    list_filter = ("status", "org")
