from django.contrib import admin
from .models import ExternalBusinessIdentity, PlaceSnapshot, Restaurant, Review

admin.site.register(Restaurant)
admin.site.register(ExternalBusinessIdentity)
admin.site.register(PlaceSnapshot)
admin.site.register(Review)
