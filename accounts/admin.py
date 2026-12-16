from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import APIKey, Membership, Organization, User

admin.site.register(User, UserAdmin)


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "created_at")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ("user", "org", "role")
    list_filter = ("role", "org")


@admin.register(APIKey)
class APIKeyAdmin(admin.ModelAdmin):
    list_display = ("name", "org", "prefix", "last_used_at", "revoked_at")
    readonly_fields = ("prefix", "key_hash", "last_used_at")
