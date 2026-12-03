from django.contrib import admin
from .models import AIProviderConfig, AIRoutingRule, AIRequest, AIResponse

admin.site.register(AIProviderConfig)
admin.site.register(AIRoutingRule)
admin.site.register(AIRequest)
admin.site.register(AIResponse)
