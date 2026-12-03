from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import transaction

from apps.competitive_analysis.services.policies import DataPolicyBlocked


def reserve_provider_budget(job, configured_estimate, provider):
    internal_mode = settings.APPERTIVO_INTERNAL_TOOL_MODE
    if internal_mode:
        if not job.cost_unknown:
            job.cost_unknown = True
            job.save(update_fields=["cost_unknown", "updated_at"])
        return Decimal("0")
    if job.research_budget_usd is None and not internal_mode:
        raise DataPolicyBlocked("A research budget is required before paid provider requests can run.")
    try:
        amount = Decimal(str(configured_estimate))
    except (InvalidOperation, TypeError):
        amount = Decimal("0")
    if amount <= 0:
        job.cost_unknown = True
        job.save(update_fields=["cost_unknown", "updated_at"])
        if internal_mode:
            return Decimal("0")
        raise DataPolicyBlocked(f"{provider} cost is not configured; research is paused before making the request.")
    with transaction.atomic():
        locked_job = type(job).objects.select_for_update().get(pk=job.pk)
        reserved = (locked_job.estimated_cost_usd or Decimal("0")) + amount
        if locked_job.research_budget_usd is not None and reserved > locked_job.research_budget_usd:
            raise DataPolicyBlocked(f"Research budget reached before the {provider} request.")
        locked_job.estimated_cost_usd = reserved
        locked_job.save(update_fields=["estimated_cost_usd", "updated_at"])
        job.estimated_cost_usd = reserved
    return amount


def reserve_ai_budget(job, prompt, *, max_output_tokens=None):
    if settings.APPERTIVO_INTERNAL_TOOL_MODE:
        if not job.cost_unknown:
            job.cost_unknown = True
            job.save(update_fields=["cost_unknown", "updated_at"])
        return Decimal("0")
    if job.research_budget_usd is None:
        raise DataPolicyBlocked("A research budget is required before AI requests can run.")
    category = "structured"
    provider = settings.AI_ROUTING_DEFAULTS.get(category, "openai")
    try:
        from apps.ai_engine.models import AIRoutingRule
        rule = AIRoutingRule.objects.filter(task_category=category, enabled=True).first()
        if rule:
            if rule.max_input_chars and len(prompt) > rule.max_input_chars:
                provider = settings.AI_ROUTING_DEFAULTS.get("large_context", "gemini")
            else:
                provider = rule.provider
    except Exception:
        pass
    pricing = settings.AI_COST_PER_MILLION_TOKENS.get(provider, {})
    try:
        input_rate = Decimal(str(pricing.get("input", "")))
        output_rate = Decimal(str(pricing.get("output", "")))
        input_tokens = Decimal((len(prompt) + 2) // 3) * Decimal("1.2")
        output_tokens = Decimal(max_output_tokens or settings.AI_MAX_OUTPUT_TOKENS)
        estimate = ((input_tokens * input_rate) + (output_tokens * output_rate)) / Decimal(1_000_000)
    except (InvalidOperation, TypeError):
        estimate = Decimal("0")
    if estimate <= 0:
        job.cost_unknown = True
        job.save(update_fields=["cost_unknown", "updated_at"])
        if not settings.APPERTIVO_INTERNAL_TOOL_MODE:
            raise DataPolicyBlocked(f"{provider} token pricing is not configured; research is paused before the AI request.")
        return reserve_provider_budget(job, "0", provider)
    return reserve_provider_budget(job, estimate, provider)
