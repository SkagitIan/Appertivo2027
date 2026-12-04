from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import Organization, OrganizationMembership, ToolAccess, User

@admin.register(User)
class AppertivoUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("Appertivo", {"fields": ("display_name",)}),)
    add_fieldsets = UserAdmin.add_fieldsets + (("Appertivo", {"fields": ("display_name",)}),)

admin.site.register(Organization)
admin.site.register(OrganizationMembership)


@admin.register(ToolAccess)
class ToolAccessAdmin(admin.ModelAdmin):
    list_display = ("restaurant", "tool")
    search_fields = ("restaurant__name",)
