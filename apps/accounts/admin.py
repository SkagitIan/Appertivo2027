from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import Organization, OrganizationMembership, User

@admin.register(User)
class AppertivoUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("Appertivo", {"fields": ("display_name",)}),)
    add_fieldsets = UserAdmin.add_fieldsets + (("Appertivo", {"fields": ("display_name",)}),)

admin.site.register(Organization)
admin.site.register(OrganizationMembership)
