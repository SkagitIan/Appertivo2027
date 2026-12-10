"""Run a review analysis: extract signals, summarize each venue, compare the market.

Reads reviews already stored by market data acquisition. Never collects data.
The only paid calls are the AI extraction and comparison calls, capped per run.
"""
from math import ceil

from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from apps.market_data.models import CompetitorSet, ExtractedMenu, Venue, VenueReview
from apps.review_analysis.models import MarketReport, ReviewAnalysisRun, ReviewExtraction
from apps.review_analysis.services.budget import AICallBudgetExceeded
from apps.review_analysis.services.market import MarketReportError, build_market_report
from apps.review_analysis.services.signals import extract_for_reviews, input_hash
from apps.review_analysis.services.summary import build_venue_summary

NOTE_LIMIT = 300


def competitors_from_latest_set(subject):
    """Matched competitors from the subject's newest competitor set, in rank order."""
    competitor_set = CompetitorSet.objects.filter(subject=subject).exclude(status=CompetitorSet.Status.FAILED).first()
    if competitor_set is None:
        return []
    seen, venues = set(), []
    for entry in competitor_set.entries.filter(match_status="matched", venue__isnull=False).select_related("venue"):
        if entry.venue_id != subject.pk and entry.venue_id not in seen:
            seen.add(entry.venue_id)
            venues.append(entry.venue)
    return venues


def competitors_for_restaurant(restaurant, usable_only=True):
    """The owner's competitor list: the latest matched set, minus venues the owner left out, plus ones they added."""
    from apps.market_data.models import CompetitorChoice

    subject = restaurant.venue
    if subject is None:
        return []
    choices = {c.venue_id: c.choice for c in CompetitorChoice.objects.filter(restaurant=restaurant).select_related("venue")}
    venues = [v for v in competitors_from_latest_set(subject) if choices.get(v.pk) != CompetitorChoice.Choice.EXCLUDE]
    have = {v.pk for v in venues}
    for choice in CompetitorChoice.objects.filter(restaurant=restaurant, choice=CompetitorChoice.Choice.INCLUDE).select_related("venue"):
        if choice.venue_id not in have and choice.venue_id != subject.pk:
            venues.append(choice.venue)
    from apps.market_data.services.usable import with_text_reviews

    return with_text_reviews(venues) if usable_only else venues


def create_run(subject, competitors, *, organization=None, user=None, provider=""):
    competitors = [venue for venue in competitors if venue.pk != subject.pk]
    run = ReviewAnalysisRun.objects.create(subject=subject, organization=organization, initiated_by=user, review_provider=provider)
    run.competitors.set(competitors)
    return run


def venue_reviews(venue):
    """Every unexpired stored review for the venue, oldest first."""
    query = VenueReview.objects.filter(venue=venue).filter(Q(content_expires_at__isnull=True) | Q(content_expires_at__gt=timezone.now()))
    return list(query.order_by("published_at", "pk"))


def menu_names(venue):
    menu = ExtractedMenu.current_for(venue, usable_only=True)
    return sorted({item.name.strip() for item in menu.items.all() if item.name.strip()}) if menu else []


def _pending(run, reviews, names):
    """Reviews that still need an AI call: no extraction in this run and none reusable from earlier runs."""
    done = set(ReviewExtraction.objects.filter(run=run).values_list("review_id", flat=True))
    pending = []
    for review in reviews:
        if not review.text.strip() or review.pk in done:
            continue
        if ReviewExtraction.objects.filter(review=review, input_hash=input_hash(review, names)).exists():
            continue
        pending.append(review)
    return pending


def plan_run(run):
    """Counts and the number of AI calls the run would make. No calls are made."""
    batch = settings.REVIEW_EXTRACTION_BATCH_SIZE
    venues, calls = [], 0
    for role, venue in [("subject", run.subject)] + [("competitor", v) for v in run.competitors.all()]:
        reviews = venue_reviews(venue)
        pending = _pending(run, reviews, menu_names(venue))
        calls += ceil(len(pending) / batch) if pending else 0
        venues.append({"venue": venue.name, "role": role, "stored_reviews": len(reviews),
                       "with_text": sum(1 for r in reviews if r.text.strip()), "needs_ai": len(pending)})
    return {"venues": venues, "planned_ai_calls": calls + 1, "call_cap": settings.REVIEW_ANALYSIS_MAX_AI_CALLS}


def _note(run, text):
    run.notes = (run.notes or []) + [text[:NOTE_LIMIT]]


def _add_ingredient_section(run):
    """Code-only ingredient view; a failure here is a note, never a failed run."""
    from apps.review_analysis.services.ingredients import build_ingredient_section

    report = MarketReport.objects.filter(run=run).first()
    if report is None:
        return
    try:
        report.ingredient_section = build_ingredient_section(run)
        report.save(update_fields=["ingredient_section", "updated_at"])
    except Exception as exc:
        _note(run, f"Ingredient section failed ({type(exc).__name__}: {exc})")


def run_review_analysis(run, *, extractor=None, market_extractor=None):
    """Execute the analysis. Failures in one venue or in the comparison are recorded as notes, not raised."""
    plan = plan_run(run)
    if plan["planned_ai_calls"] > plan["call_cap"] and not (extractor or market_extractor):
        raise AICallBudgetExceeded(f"This run needs about {plan['planned_ai_calls']} AI calls; the limit is {plan['call_cap']}.")
    run.status, run.started_at, run.notes = ReviewAnalysisRun.Status.RUNNING, timezone.now(), []
    stored = {venue.pk: venue_reviews(venue) for venue in [run.subject, *run.competitors.all()]}
    dates = [r.published_at.date() for reviews in stored.values() for r in reviews if r.published_at]
    run.period_start, run.period_end = (min(dates) if dates else None), timezone.localdate()
    run.save()
    budget_hit = False
    for role, venue in [("subject", run.subject)] + [("competitor", v) for v in run.competitors.all()]:
        if not budget_hit:
            try:
                extract_for_reviews(run, venue, stored[venue.pk], menu_names(venue), extractor=extractor)
            except AICallBudgetExceeded as exc:
                budget_hit = True
                _note(run, str(exc))
            except Exception as exc:  # a failed venue is a gap, not a failed run
                _note(run, f"{venue.name}: extraction failed ({type(exc).__name__}: {exc})")
        if ReviewExtraction.objects.filter(run=run, review__venue=venue).exists():
            build_venue_summary(run, venue, role=role, window_reviews=len(stored[venue.pk]))
        else:
            _note(run, f"{venue.name}: no reviews were analyzed.")
    try:
        build_market_report(run, extractor=market_extractor)
    except MarketReportError as exc:
        _note(run, f"Market comparison not built: {exc}")
    except Exception as exc:
        _note(run, f"Market comparison failed ({type(exc).__name__}: {exc})")
    _add_ingredient_section(run)
    analyzed_subject = ReviewExtraction.objects.filter(run=run, review__venue=run.subject).exists()
    has_report = MarketReport.objects.filter(run=run).exists()
    if not analyzed_subject and not has_report:
        run.status = ReviewAnalysisRun.Status.FAILED
    else:
        run.status = ReviewAnalysisRun.Status.PARTIAL if run.notes else ReviewAnalysisRun.Status.COMPLETE
    run.finished_at = timezone.now()
    run.save()
    return run
