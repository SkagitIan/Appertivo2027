from django.contrib import admin, messages
from django.urls import reverse

from .models import ExternalBusinessIdentity, PlaceSnapshot, Restaurant, Review


@admin.register(Restaurant)
class RestaurantAdmin(admin.ModelAdmin):
    actions = ["start_acquisition_run"]

    @admin.action(description="Start market data acquisition run (paid provider calls)")
    def start_acquisition_run(self, request, queryset):
        # Imported here so the restaurants app does not import market_data at load time.
        from apps.market_data.services.runner import start_run

        for restaurant in queryset:
            try:
                run = start_run(restaurant, user=request.user)
            except ValueError as error:
                self.message_user(request, f"{restaurant}: {error}", messages.ERROR)
                continue
            url = reverse("admin:market_data_acquisitionrun_change", args=[run.pk])
            self.message_user(request, f"{restaurant}: acquisition run #{run.pk} queued ({url}).", messages.SUCCESS)


admin.site.register(ExternalBusinessIdentity)
admin.site.register(PlaceSnapshot)
admin.site.register(Review)
