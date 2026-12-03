from django.apps import AppConfig
from django.contrib.admin.apps import AdminConfig

class AppertivoAdminConfig(AdminConfig):
    name = "django.contrib.admin"
    default_site = "apps.admin_dashboard.admin_site.AppertivoAdminSite"

class AdminDashboardConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.admin_dashboard"
    label = "admin_dashboard"

