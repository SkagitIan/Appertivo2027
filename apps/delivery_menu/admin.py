from django.contrib import admin

from .models import DeliveryMenuPlan, ItemRecommendation, MenuAnalysis

admin.site.register((MenuAnalysis, ItemRecommendation, DeliveryMenuPlan))

