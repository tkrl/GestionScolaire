# accounts/admin.py
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from .models import Utilisateur


@admin.register(Utilisateur)
class UserAdmin(BaseUserAdmin):
    ordering = ("email",)
    list_display = ("email", "nom", "prenom", "role", "is_staff", "is_active")
    list_filter = ("is_active", "is_superuser", "role", "groups")
    search_fields = ("email", "nom", "prenom")
    filter_horizontal = ("groups", "user_permissions")
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        (
            "Infos perso",
            {"fields": ("nom", "prenom", "role", "telephone", "a2fa_active")},
        ),
        ("Permissions", {"fields": ("is_active", "is_superuser", "groups", "user_permissions")}),
        ("Dates", {"fields": ("last_login", "created_at", "updated_at")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("email", "password1", "password2", "nom", "prenom"),
            },
        ),
    )
    readonly_fields = ("last_login", "created_at", "updated_at")
