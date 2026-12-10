"""Queues the AI ingredient pass. The cap is checked again inside the job before any call."""
import logging

from django.conf import settings
from django.db import transaction

from apps.market_data.models import Venue
from apps.menu_analysis.services import ai_resolve

logger = logging.getLogger(__name__)


def execute_ai(venue_id):
    venue = Venue.objects.get(pk=venue_id)
    try:
        return ai_resolve.resolve_with_ai(venue)
    except Exception:
        logger.exception("Menu AI pass failed for venue %s (AI calls are logged under AI requests)", venue_id)
        raise


def start_ai(venue):
    """Queue the pass (or run it here when MENU_ANALYSIS_DISPATCH is "inline", used by tests)."""
    if settings.MENU_ANALYSIS_DISPATCH == "inline":
        return execute_ai(venue.pk)

    def defer():
        from apps.menu_analysis.tasks import resolve_ai_job

        resolve_ai_job.defer(venue_id=venue.pk)

    transaction.on_commit(defer)
