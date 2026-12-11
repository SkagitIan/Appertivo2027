from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import Organization, OrganizationMembership, User

@admin.register(User)
class AppertivoUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("Appertivo", {"fields": ("display_name",)}),)
    add_fieldsets = UserAdmin.add_fieldsets + (("Appertivo", {"fields": ("display_name",)}),)

admin.site.register(Organization)
admin.site.register(OrganizationMembership)


from .models import ContactMessage  # noqa: E402


@admin.register(ContactMessage)
class ContactMessageAdmin(admin.ModelAdmin):
    list_display = ("created_at", "name", "email", "topic", "handled", "emailed")
    list_filter = ("topic", "handled")
    search_fields = ("name", "email", "message")
    readonly_fields = ("name", "email", "topic", "message", "user", "emailed", "created_at")
