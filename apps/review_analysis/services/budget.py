from django.conf import settings
from django.db.models import F

from apps.review_analysis.models import ReviewAnalysisRun


class AICallBudgetExceeded(RuntimeError):
    pass


def reserve_ai_call(run, count=1):
    """Count an AI call against the run's cap before it is made."""
    cap = settings.REVIEW_ANALYSIS_MAX_AI_CALLS
    run.refresh_from_db(fields=["ai_calls"])
    if run.ai_calls + count > cap:
        raise AICallBudgetExceeded(f"Review analysis would pass its limit of {cap} AI calls (REVIEW_ANALYSIS_MAX_AI_CALLS).")
    ReviewAnalysisRun.objects.filter(pk=run.pk).update(ai_calls=F("ai_calls") + count)
    run.ai_calls += count
