from django.contrib import admin
from .models import ExtractedFact, UploadedDocument

admin.site.register(UploadedDocument)
admin.site.register(ExtractedFact)
