from django.contrib import admin, messages
from django.urls import reverse

from .models import ExternalBusinessIdentity, PlaceSnapshot, Restaurant, Review


@admin.register(Restaurant)
class RestaurantAdmin(admin.ModelAdmin):
    actions = ["start_acquisition_run", "start_fresh_acquisition_run"]

    @admin.action(description="Start market data acquisition run (paid provider calls)")
    def start_acquisition_run(self, request, queryset):
        self._start(request, queryset, force_refresh=False)

    @admin.action(description="Start market data run that re-crawls websites and re-extracts menus (reuses saved reviews, searches, competitors)")
    def start_fresh_acquisition_run(self, request, queryset):
        self._start(request, queryset, force_refresh=True)

    def _start(self, request, queryset, *, force_refresh):
        # Imported here so the restaurants app does not import market_data at load time.
        from apps.market_data.services.runner import start_run

        for restaurant in queryset:
            try:
                run = start_run(restaurant, user=request.user, force_refresh=force_refresh)
            except ValueError as error:
                self.message_user(request, f"{restaurant}: {error}", messages.ERROR)
                continue
            url = reverse("admin:market_data_acquisitionrun_change", args=[run.pk])
            self.message_user(request, f"{restaurant}: acquisition run #{run.pk} queued ({url}).", messages.SUCCESS)


admin.site.register(ExternalBusinessIdentity)
admin.site.register(PlaceSnapshot)
admin.site.register(Review)
