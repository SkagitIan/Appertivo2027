"""Deterministic Phase 2 analysis services.

The service consumes Phase 1 records only. Provider acquisition belongs to the
research job and is never started from an analysis read or inspection view.
"""

import json
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.competitive_analysis.models import (
    AnalysisInput,
    AnalysisRun,
    AnalysisStage,
    DemandSignal,
    Finding,
    Menu,
    MenuItem,
    Metric,
    ProductMatch,
    Recommendation,
    ReviewTopicClassification,
    ResearchJob,
)
from apps.competitive_analysis.services.costs import reserve_ai_budget
from apps.restaurants.models import Review, Restaurant


ANALYSIS_VERSION = "analysis-v1"
TAXONOMY_VERSION = "reviews-v1"
REVIEW_TOPICS = {"food", "service", "value", "speed", "atmosphere", "cleanliness", "consistency", "convenience"}
REVIEW_SENTIMENTS = {choice for choice, _ in ReviewTopicClassification.Sentiment.choices}

STAGE_DEFINITIONS = (
    ("menu_pricing", (), "Compare eligible menu products and price benchmarks."),
    ("customer_experience", (), "Calculate review and topic metrics."),
    ("unmet_demand", ("customer_experience",), "Cross-reference explicit requests with observed supply."),
    ("operations", (), "Compare observed hours, services and amenities."),
    ("marketing", (), "Summarize verified promotions, events and coverage."),
    ("digital_visibility", (), "Inspect observable public customer journey fields."),
    ("market_positioning", ("menu_pricing", "customer_experience"), "Describe transparent qualitative positioning."),
    ("threats_and_change", (), "Record current change observations without inventing trends."),
    ("synthesis", ("menu_pricing", "customer_experience", "unmet_demand", "operations", "marketing", "digital_visibility", "market_positioning"), "Create evidence-linked recommendations."),
    ("validation", ("synthesis",), "Validate inputs, evidence and quantitative claims."),
)


def _decimal(value):
    if value is None or value == "":
        return None
    try:
        value = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return value if value.is_finite() else None


def _round(value, places=2):
    number = _decimal(value)
    return number.quantize(Decimal("1." + "0" * places)) if number is not None else None


def _median(values):
    values = sorted(value for value in (_decimal(item) for item in values) if value is not None)
    if not values:
        return None
    middle = len(values) // 2
    if len(values) % 2:
        return values[middle]
    return (values[middle - 1] + values[middle]) / Decimal("2")


def _tokens(value):
    words = re.findall(r"[a-z0-9]+", str(value or "").casefold())
    return {word for word in words if word not in {"the", "and", "with", "of", "a", "an", "for"}}


def _menu_is_eligible(menu):
    if menu.status in {"expired", "conflicting"}:
        return False
    evidence = menu.source_evidence
    return not evidence or not evidence.expires_at or evidence.expires_at > timezone.now()


def _eligible_menus(restaurant):
    menus = restaurant.intelligence_menus.select_related("source_evidence").prefetch_related("items")
    return [menu for menu in menus if _menu_is_eligible(menu)]


def _eligible_restaurants(run):
    ids = [item.get("restaurant_id") for item in run.competitor_cohort if item.get("restaurant_id")]
    rows = list(Restaurant.objects.filter(pk__in=ids))
    return [run.subject] + [row for row in rows if row.pk != run.subject_id]


def _cohort_for(run, restaurant_id):
    if restaurant_id == run.subject_id:
        return "subject"
    row = next((item for item in run.competitor_cohort if item.get("restaurant_id") == restaurant_id), None)
    return (row or {}).get("classification", "competitor")


def _reference_for_menu(menu):
    return f"menu:{menu.pk}:{menu.observed_at.isoformat()}"


def _reference_for_review(review):
    return f"review:{review.pk}:{review.published_at.isoformat() if review.published_at else 'unknown'}"


def _create_metric(run, *, domain, key, label="", value=None, value_text="", is_unknown=False,
                   numerator=None, denominator=None, aggregation_method="", eligible_cohort="",
                   units="", source_references=None, rounding=None):
    numeric = _decimal(value)
    if is_unknown and numeric is not None:
        raise ValueError("Unknown metrics cannot contain a numeric value.")
    if numeric is not None and not numeric.is_finite():
        raise ValueError("Metric values must be finite.")
    metric, _ = Metric.objects.update_or_create(
        run=run, domain=domain, key=key, eligible_cohort=eligible_cohort,
        defaults={
            "label": label, "value_decimal": numeric, "value_text": value_text[:500],
            "is_unknown": is_unknown, "numerator": _decimal(numerator), "denominator": _decimal(denominator),
            "aggregation_method": aggregation_method, "units": units,
            "source_references": source_references or [], "rounding": rounding,
        },
    )
    return metric


def _create_finding(run, *, domain, title, description, classification=Finding.Classification.NEUTRAL,
                    subject_metric=None, benchmark_metric=None, units="", population="", sample_size=None,
                    denominator=None, coverage=None, evidence_references=None, limitations=None,
                    confidence=None, business_implication=""):
    return Finding.objects.create(
        run=run, domain=domain, title=title[:240], description=description,
        classification=classification, subject_metric=subject_metric, benchmark_metric=benchmark_metric,
        units=units, population=population, period_start=run.review_start, period_end=run.review_end,
        sample_size=sample_size, denominator=denominator, coverage=_decimal(coverage),
        evidence_references=evidence_references or [], limitations=limitations or [],
        confidence=_decimal(confidence), business_implication=business_implication,
        analysis_version=run.algorithm_version,
    )


def create_analysis_run(job, *, configuration=None):
    """Freeze Phase 1 inputs and create an idempotent analysis plan."""
    if job.status not in {ResearchJob.Status.COMPLETED, ResearchJob.Status.PARTIAL}:
        raise ValueError("A research job must be completed or partial before analysis can start.")
    configuration = dict(configuration or {})
    period_days = int(configuration.get("review_period_days", job.configuration.get("review_period_days", 90)))
    if period_days not in {30, 90, 180, 365}:
        raise ValueError("Review period must be 30, 90, 180, or 365 days.")
    review_end = date.today()
    review_start = review_end - timedelta(days=period_days)
    candidates = list(job.candidates.filter(selected=True, restaurant__isnull=False).order_by("-confidence", "pk"))
    cohort = [{"candidate_id": candidate.pk, "restaurant_id": candidate.restaurant_id,
               "name": candidate.name, "classification": candidate.classification}
              for candidate in candidates]
    market = None
    if job.subject.city:
        from apps.competitive_analysis.models import RegionalMarket
        market = RegionalMarket.objects.filter(name__iexact=job.subject.city, geography_type="city").first()
    with transaction.atomic():
        run = AnalysisRun.objects.create(
            research_job=job, subject=job.subject, market=market,
            configuration={"review_period_days": period_days, "enable_ai": bool(configuration.get("enable_ai", False)), **configuration},
            competitor_cohort=cohort, effective_observation_date=review_end,
            review_start=review_start, review_end=review_end,
            taxonomy_version=configuration.get("taxonomy_version", TAXONOMY_VERSION),
            algorithm_version=configuration.get("algorithm_version", ANALYSIS_VERSION),
            prompt_versions=configuration.get("prompt_versions", {}), model_versions=configuration.get("model_versions", {}),
        )
        restaurants = _eligible_restaurants(run)
        for restaurant in restaurants:
            menus = _eligible_menus(restaurant)
            for menu in menus:
                AnalysisInput.objects.create(
                    run=run, restaurant=restaurant, input_type="menu", object_type="Menu",
                    object_id=str(menu.pk), version_reference=_reference_for_menu(menu),
                    source_references=[f"evidence:{menu.source_evidence_id}"] if menu.source_evidence_id else [],
                    observed_at=menu.observed_at, expires_at=menu.source_evidence.expires_at if menu.source_evidence_id else None,
                    metadata={"sales_channel": menu.sales_channel, "currency": menu.currency},
                )
            reviews = _reviews_for_run(run, restaurant, include_empty=True)
            for review in reviews:
                AnalysisInput.objects.create(
                    run=run, restaurant=restaurant, input_type="review", object_type="Review",
                    object_id=str(review.pk), version_reference=_reference_for_review(review),
                    source_references=[f"review:{review.pk}"], observed_at=review.published_at or review.retrieved_at,
                    expires_at=review.content_expires_at,
                )
        run.frozen_input_summary = {
            "restaurants": [restaurant.pk for restaurant in restaurants],
            "menu_inputs": run.inputs.filter(input_type="menu").count(),
            "review_inputs": run.inputs.filter(input_type="review").count(),
            "competitor_count": len(cohort),
        }
        run.save(update_fields=["frozen_input_summary", "updated_at"])
        for index, (name, dependencies, _) in enumerate(STAGE_DEFINITIONS, start=1):
            AnalysisStage.objects.create(run=run, name=name, stage_order=index, dependencies=list(dependencies))
    return run


def _reviews_for_run(run, restaurant, *, include_empty=False):
    query = Review.objects.filter(restaurant=restaurant, published_at__date__gte=run.review_start, published_at__date__lte=run.review_end)
    query = query.filter(Q(content_expires_at__isnull=True) | Q(content_expires_at__gt=timezone.now()))
    rows = list(query.order_by("published_at", "pk"))
    unique = {}
    for review in rows:
        if not include_empty and not review.text.strip():
            continue
        key = (review.provider, review.external_id or f"pk:{review.pk}")
        unique.setdefault(key, review)
    return list(unique.values())


def _comparison_price(item):
    price = _decimal(item.base_price)
    if price is None:
        return None
    for field in (item.modifiers, item.optional_additions):
        for modifier in field or []:
            if not isinstance(modifier, dict):
                continue
            if not (modifier.get("selected") or modifier.get("applied") or modifier.get("required_for_comparison") or modifier.get("included_in_comparison")):
                continue
            amount = _decimal(modifier.get("price") or modifier.get("amount"))
            if amount is not None:
                price += amount
    return price.quantize(Decimal("0.01"))


def _match_items(subject_item, competitor_item):
    if subject_item.currency != competitor_item.currency:
        return ProductMatch.MatchType.UNSUITABLE, "Currency differs.", Decimal("0.10")
    if subject_item.meal_period and competitor_item.meal_period and subject_item.meal_period.casefold() != competitor_item.meal_period.casefold():
        return ProductMatch.MatchType.UNSUITABLE, "Meal period differs.", Decimal("0.10")
    if subject_item.size_or_quantity and competitor_item.size_or_quantity and subject_item.size_or_quantity.casefold() != competitor_item.size_or_quantity.casefold():
        return ProductMatch.MatchType.PARTIAL, "Size or quantity is not equivalent.", Decimal("0.45")
    subject_key = subject_item.normalized_category or subject_item.product_type or subject_item.original_name
    competitor_key = competitor_item.normalized_category or competitor_item.product_type or competitor_item.original_name
    if subject_item.normalized_category and competitor_item.normalized_category and subject_item.normalized_category.casefold() != competitor_item.normalized_category.casefold():
        return ProductMatch.MatchType.UNSUITABLE, "Category differs.", Decimal("0.10")
    left, right = _tokens(subject_key), _tokens(competitor_key)
    if not left or not right:
        return ProductMatch.MatchType.UNSUITABLE, "Comparable product label is missing.", Decimal("0.10")
    overlap = len(left & right) / max(len(left | right), 1)
    if overlap == 1:
        return ProductMatch.MatchType.EXACT, "Normalized product labels match.", Decimal("0.98")
    if overlap >= 0.5 or (subject_item.normalized_category and subject_item.normalized_category.casefold() == competitor_item.normalized_category.casefold()):
        return ProductMatch.MatchType.COMPARABLE, "Category and product terms overlap.", Decimal("0.80")
    if overlap > 0:
        return ProductMatch.MatchType.PARTIAL, "Some product terms overlap; inspect before using as a benchmark.", Decimal("0.50")
    return ProductMatch.MatchType.UNSUITABLE, "No comparable product terms found.", Decimal("0.05")


def analyze_menu_pricing(run):
    subject_menus = _eligible_menus(run.subject)
    if not subject_menus:
        _create_metric(run, domain="menu", key="subject_menu_count", label="Eligible subject menus", value=0, units="menus", is_unknown=True)
        return {"status": AnalysisStage.Status.PARTIAL, "message": "No eligible subject menu versions were available."}
    competitor_rows = [row for row in _eligible_restaurants(run) if row.pk != run.subject_id]
    all_subject_items = [item for menu in subject_menus for item in menu.items.all() if not item.conflict_flag and _comparison_price(item) is not None]
    matches = []
    for subject_item in all_subject_items:
        best_by_restaurant = {}
        for competitor in competitor_rows:
            competitor_items = [item for menu in _eligible_menus(competitor) for item in menu.items.all() if not item.conflict_flag and _comparison_price(item) is not None]
            ranked = sorted(((_match_items(subject_item, item), item) for item in competitor_items), key=lambda row: row[0][2], reverse=True)
            if not ranked or ranked[0][0][0] == ProductMatch.MatchType.UNSUITABLE:
                continue
            best_by_restaurant[competitor.pk] = ranked[0]
        for competitor_id, ((match_type, rationale, confidence), item) in best_by_restaurant.items():
            competitor = next(row for row in competitor_rows if row.pk == competitor_id)
            match, _ = ProductMatch.objects.update_or_create(
                run=run, subject_item=subject_item, competitor_item=item,
                defaults={"competitor": competitor, "match_type": match_type, "rationale": rationale,
                          "confidence": confidence, "exclusions": [], "subject_price": _comparison_price(subject_item),
                          "competitor_price": _comparison_price(item),
                          "source_references": [_reference_for_menu(subject_item.menu), _reference_for_menu(item.menu)]},
            )
            matches.append(match)
        prices = [match.competitor_price for match in matches if match.subject_item_id == subject_item.pk and match.match_type in {ProductMatch.MatchType.EXACT, ProductMatch.MatchType.COMPARABLE}]
        if not prices:
            continue
        subject_price = _comparison_price(subject_item)
        benchmark = _median(prices)
        cohort = "direct"
        eligible = sum(1 for item in run.competitor_cohort if item.get("classification") == cohort and item.get("restaurant_id") in {match.competitor_id for match in matches if match.subject_item_id == subject_item.pk})
        eligible = max(eligible, len(prices))
        benchmark_metric = _create_metric(run, domain="menu", key=f"price_benchmark_{subject_item.pk}", label=f"Benchmark for {subject_item.original_name}", value=benchmark, numerator=len(prices), denominator=eligible, aggregation_method="restaurant_weighted_median", eligible_cohort=cohort, units=subject_item.currency, source_references=[_reference_for_menu(subject_item.menu)], rounding=2)
        subject_metric = _create_metric(run, domain="menu", key=f"subject_price_{subject_item.pk}", label=f"Subject price for {subject_item.original_name}", value=subject_price, numerator=1, denominator=1, aggregation_method="observed_base_plus_configured_modifier", eligible_cohort="subject", units=subject_item.currency, source_references=[_reference_for_menu(subject_item.menu)], rounding=2)
        gap = ((subject_price - benchmark) / benchmark * Decimal("100")) if benchmark else None
        _create_metric(run, domain="menu", key=f"price_gap_pct_{subject_item.pk}", label=f"Price difference for {subject_item.original_name}", value=_round(gap, 2), units="percent", eligible_cohort=cohort, source_references=[_reference_for_menu(subject_item.menu)], rounding=2)
        if len(prices) >= 3:
            description = f"{subject_item.original_name} was observed at {subject_price} {subject_item.currency}; the restaurant-weighted median of {len(prices)} comparable competitors was {benchmark} {subject_item.currency}."
            limitations = ["A price gap is not evidence of an appropriate price change."]
        else:
            description = f"{subject_item.original_name} was observed at {subject_price} {subject_item.currency}; {len(prices)} pairwise comparable observations were available at a median of {benchmark} {subject_item.currency}."
            limitations = ["Fewer than three competitors are available; this is not a market median.", "A price gap is not evidence of an appropriate price change."]
        _create_finding(run, domain="menu", title=f"Observed price comparison: {subject_item.original_name}", description=description, subject_metric=subject_metric, benchmark_metric=benchmark_metric, units=subject_item.currency, population="Comparable menu items", sample_size=len(prices), denominator=eligible, coverage=Decimal(len(prices)) / Decimal(max(len(competitor_rows), 1)), evidence_references=[_reference_for_menu(subject_item.menu)], limitations=limitations, confidence=Decimal("0.80") if len(prices) >= 3 else Decimal("0.55"), business_implication="Use this as a monitored comparison and investigate portions, ingredients and service context before changing price.")
    _create_metric(run, domain="menu", key="matched_product_count", label="Comparable product matches", value=len(matches), units="matches", source_references=[])
    if not matches:
        return {"status": AnalysisStage.Status.PARTIAL, "message": "No eligible comparable menu products were found."}
    return {"references": [f"product_match:{match.pk}" for match in matches]}


REVIEW_SCHEMA = {"type": "object", "additionalProperties": False, "properties": {"reviews": {"type": "array", "items": {"type": "object", "additionalProperties": False, "properties": {"review_id": {"type": "integer"}, "topics": {"type": "array", "items": {"type": "object", "additionalProperties": False, "properties": {"topic": {"type": "string"}, "subtopic": {"type": "string"}, "sentiment": {"type": "string"}, "mentioned_product": {"type": "string"}, "explicit_request": {"type": "string"}, "service_channel": {"type": "string"}, "occasion": {"type": "string"}, "confidence": {"type": "number"}}, "required": ["topic", "subtopic", "sentiment", "mentioned_product", "explicit_request", "service_channel", "occasion", "confidence"]}},}, "required": ["review_id", "topics"]}}}, "required": ["reviews"]}


def _save_review_classifications(run, payload, allowed_reviews):
    allowed = {review.pk: review for review in allowed_reviews}
    for item in payload.get("reviews", []):
        review = allowed.get(item.get("review_id"))
        if not review or not review.text.strip():
            continue
        for topic in item.get("topics", []):
            name = str(topic.get("topic", "")).casefold()
            sentiment = str(topic.get("sentiment", "")).casefold()
            confidence = _decimal(topic.get("confidence"))
            if name not in REVIEW_TOPICS or sentiment not in REVIEW_SENTIMENTS or confidence is None or not 0 <= confidence <= 1:
                raise ValueError("AI review classification failed strict taxonomy validation.")
            ReviewTopicClassification.objects.update_or_create(
                run=run, review=review, topic=name,
                defaults={"subtopic": str(topic.get("subtopic", ""))[:100], "sentiment": sentiment,
                          "mentioned_product": str(topic.get("mentioned_product", ""))[:240],
                          "explicit_request": str(topic.get("explicit_request", ""))[:2000],
                          "service_channel": str(topic.get("service_channel", ""))[:100],
                          "occasion": str(topic.get("occasion", ""))[:100], "confidence": confidence,
                          "evidence_references": [_reference_for_review(review)]},
            )


def _classify_review_batch(run, reviews, classifier=None):
    if not reviews:
        return
    if classifier:
        _save_review_classifications(run, classifier(reviews), reviews)
        return
    if not run.configuration.get("enable_ai"):
        return
    from apps.ai_engine.services.gateway import AIGateway
    prompt = json.dumps([{ "review_id": review.pk, "text": review.text[:3000] } for review in reviews], ensure_ascii=False)
    reserve_ai_budget(run.research_job, prompt)
    result = AIGateway().generate(prompt, task_category="large_context", system_instruction="Classify only the supplied restaurant review text. Do not infer identity or demographics. Return one or more allowed topics only.", response_schema=REVIEW_SCHEMA, restaurant=run.subject)
    structured = result.get("structured_output")
    if not isinstance(structured, dict):
        raise ValueError("AI provider did not return a valid review classification result.")
    _save_review_classifications(run, structured, reviews)


def analyze_customer_experience(run, *, classifier=None):
    restaurants = _eligible_restaurants(run)
    all_text_reviews = []
    for restaurant in restaurants:
        reviews = _reviews_for_run(run, restaurant)
        all_text_reviews.extend(reviews)
        batch_size = max(1, min(int(run.configuration.get("review_batch_size", 20)), 50))
        for start in range(0, len(reviews), batch_size):
            _classify_review_batch(run, reviews[start:start + batch_size], classifier=classifier)
        all_reviews = _reviews_for_run(run, restaurant, include_empty=True)
        ratings = [_decimal(review.rating) for review in all_reviews if _decimal(review.rating) is not None]
        avg = sum(ratings, Decimal("0")) / Decimal(len(ratings)) if ratings else None
        references = [_reference_for_review(review) for review in all_reviews]
        _create_metric(run, domain="customer_experience", key="review_volume", label="Review volume", value=len(all_reviews), numerator=len(all_reviews), denominator=len(all_reviews), aggregation_method="deduplicated_review_count", eligible_cohort=_cohort_for(run, restaurant.pk), units="reviews", source_references=references)
        _create_metric(run, domain="customer_experience", key="average_rating", label="Average rating", value=_round(avg, 2), is_unknown=avg is None, numerator=sum(ratings, Decimal("0")) if ratings else None, denominator=len(ratings) if ratings else None, aggregation_method="arithmetic_mean", eligible_cohort=_cohort_for(run, restaurant.pk), units="stars", source_references=references, rounding=2)
        responses = [review for review in all_reviews if review.owner_response.strip()]
        _create_metric(run, domain="customer_experience", key="response_rate", label="Owner response rate", value=_round(Decimal(len(responses)) / Decimal(len(all_reviews)) * Decimal("100"), 2) if all_reviews else None, is_unknown=not bool(all_reviews), numerator=len(responses), denominator=len(all_reviews), aggregation_method="responses_divided_by_reviews", eligible_cohort=_cohort_for(run, restaurant.pk), units="percent", source_references=references, rounding=2)
    topic_rows = list(run.review_classifications.select_related("review"))
    for topic in sorted(REVIEW_TOPICS):
        rows = [row for row in topic_rows if row.topic == topic]
        sentiments = Counter(row.sentiment for row in rows)
        _create_metric(run, domain="customer_experience", key=f"topic_mentions_{topic}", label=f"{topic.title()} topic mentions", value=len({row.review_id for row in rows}), numerator=len({row.review_id for row in rows}), denominator=len({review.pk for review in all_text_reviews}), aggregation_method="one_vote_per_review_per_topic", eligible_cohort="market", units="reviews", source_references=[_reference_for_review(row.review) for row in rows])
        _create_metric(run, domain="customer_experience", key=f"topic_sentiment_{topic}", label=f"{topic.title()} sentiment", value_text=json.dumps(dict(sentiments), sort_keys=True), eligible_cohort="market", units="counts", source_references=[_reference_for_review(row.review) for row in rows])
    averages = [metric.value_decimal for metric in run.metrics.filter(domain="customer_experience", key="average_rating", eligible_cohort__in=["direct", "indirect", "aspirational"]) if metric.value_decimal is not None]
    subject_metric = run.metrics.filter(domain="customer_experience", key="average_rating", eligible_cohort="subject").first()
    benchmark = _median(averages)
    if subject_metric and benchmark is not None and averages:
        benchmark_metric = _create_metric(run, domain="customer_experience", key="market_average_rating", label="Restaurant-weighted competitor average rating", value=benchmark, numerator=len(averages), denominator=len(averages), aggregation_method="median_of_restaurant_averages", eligible_cohort="market", units="stars", rounding=2)
        classification = Finding.Classification.STRENGTH if subject_metric.value_decimal >= benchmark else Finding.Classification.WEAKNESS
        _create_finding(run, domain="customer_experience", title="Observed rating comparison", description=f"The subject average rating was {subject_metric.value_decimal}; the median of {len(averages)} eligible competitor restaurant averages was {benchmark}.", classification=classification, subject_metric=subject_metric, benchmark_metric=benchmark_metric, units="stars", population="Deduplicated reviews", sample_size=int(subject_metric.denominator or 0), denominator=sum(int(metric.denominator or 0) for metric in run.metrics.filter(domain="customer_experience", key="average_rating", eligible_cohort__in=["direct", "indirect", "aspirational"])), evidence_references=[_reference_for_review(review) for review in all_text_reviews], limitations=["Ratings and review text are observations, not sales data."], confidence=Decimal("0.70") if len(averages) >= 3 else Decimal("0.55"), business_implication="Use topic-level evidence and operating context before choosing an intervention.")
    if not all_text_reviews:
        return {"status": AnalysisStage.Status.PARTIAL, "message": "No text-bearing reviews were available for sentiment analysis."}
    return {"references": [f"review_topic:{row.pk}" for row in topic_rows]}


def analyze_unmet_demand(run):
    rows = list(run.review_classifications.filter(explicit_request__gt="").select_related("review"))
    grouped = defaultdict(list)
    for row in rows:
        normalized = " ".join(_tokens(row.explicit_request))[:240]
        if normalized:
            grouped[normalized].append(row)
    competitor_rows = [restaurant for restaurant in _eligible_restaurants(run) if restaurant.pk != run.subject_id]
    created = []
    for normalized, signals in grouped.items():
        review_ids = {row.review_id for row in signals}
        restaurant_ids = {row.review.restaurant_id for row in signals}
        supply_known = bool(competitor_rows) and all(_eligible_menus(restaurant) for restaurant in competitor_rows)
        supply_count = 0
        for restaurant in competitor_rows:
            for menu in _eligible_menus(restaurant):
                for item in menu.items.all():
                    if _tokens(normalized) & _tokens(item.original_name + " " + item.description):
                        supply_count += 1
        if not competitor_rows or not supply_known:
            supply_status = DemandSignal.SupplyStatus.NOT_COLLECTED
        elif supply_count:
            supply_status = DemandSignal.SupplyStatus.OBSERVED
        else:
            supply_status = DemandSignal.SupplyStatus.CONFIRMED_ABSENT
        strong = len(review_ids) >= int(run.configuration.get("demand_min_reviews", 5)) and len(restaurant_ids) >= int(run.configuration.get("demand_min_restaurants", 2)) and supply_status == DemandSignal.SupplyStatus.CONFIRMED_ABSENT
        signal = DemandSignal.objects.create(run=run, request_text=signals[0].explicit_request, normalized_request=normalized, signal_type="new_offering", unique_review_count=len(review_ids), restaurant_count=len(restaurant_ids), supply_status=supply_status, evidence_references=[_reference_for_review(row.review) for row in signals], limitations=[] if strong else ["Small or incomplete demand/supply sample; treat as a hypothesis."], confidence=Decimal("0.75") if strong else Decimal("0.35"), classification="opportunity" if strong else "hypothesis")
        created.append(signal)
        _create_finding(run, domain="unmet_demand", title=f"Demand signal: {signals[0].explicit_request[:180]}", description=f"{len(review_ids)} unique reviews across {len(restaurant_ids)} restaurants contain a similar explicit request. Observed supply status: {supply_status}.", classification=Finding.Classification.OPPORTUNITY if strong else Finding.Classification.NEUTRAL, population="Classified text-bearing reviews", sample_size=len(review_ids), denominator=len(rows), coverage=Decimal(len(review_ids)) / Decimal(max(len(rows), 1)), evidence_references=signal.evidence_references, limitations=signal.limitations, confidence=signal.confidence, business_implication="Validate the request with owner data and a controlled experiment; do not treat review mentions as market size or sales estimates.")
    if not created:
        return {"status": AnalysisStage.Status.PARTIAL, "message": "No explicit customer requests were classified."}
    return {"references": [f"demand_signal:{signal.pk}" for signal in created]}


def analyze_operations(run):
    known = 0
    for restaurant in _eligible_restaurants(run):
        profile = getattr(restaurant, "intelligence_profile", None)
        operations = profile.operations if profile else {}
        hours = operations.get("hours") if isinstance(operations, dict) else None
        if hours:
            known += 1
        _create_metric(run, domain="operations", key="hours_observed", label="Observed hours availability", value=1 if hours else None, is_unknown=not bool(hours), eligible_cohort=_cohort_for(run, restaurant.pk), units="boolean", source_references=[f"restaurant:{restaurant.pk}"])
    _create_metric(run, domain="operations", key="restaurant_coverage", label="Restaurants with observed operations", value=known, numerator=known, denominator=len(_eligible_restaurants(run)), aggregation_method="count_with_observed_hours", units="restaurants")
    if known < len(_eligible_restaurants(run)):
        _create_finding(run, domain="operations", title="Operations comparison has incomplete coverage", description=f"Observed operating-hour data was available for {known} of {len(_eligible_restaurants(run))} restaurants.", classification=Finding.Classification.NEUTRAL, sample_size=known, denominator=len(_eligible_restaurants(run)), coverage=Decimal(known) / Decimal(max(len(_eligible_restaurants(run)), 1)), limitations=["Unknown hours are not the same as closed."], confidence=Decimal("0.90"), business_implication="Refresh missing operating schedules before testing a service-gap hypothesis.")
        return {"status": AnalysisStage.Status.PARTIAL, "message": "Some operating schedules are unknown."}
    return {"references": []}


def analyze_marketing(run):
    activities = list(run.subject.marketing_activities.filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now())).select_related("evidence"))
    _create_metric(run, domain="marketing", key="verified_activity_count", label="Observed marketing activities", value=len(activities), units="activities", source_references=[f"evidence:{item.evidence_id}" for item in activities if item.evidence_id])
    if not activities:
        _create_finding(run, domain="marketing", title="No verified marketing activity was available", description="The Phase 1 data set did not contain an eligible observed promotion, event, loyalty program or partnership for the subject.", classification=Finding.Classification.NEUTRAL, limitations=["Missing social access is not inactivity."], confidence=Decimal("0.90"), business_implication="Treat marketing activity as not collected until an authorized source is refreshed.")
        return {"status": AnalysisStage.Status.PARTIAL, "message": "No verified marketing activities were available."}
    return {"references": [f"marketing_activity:{item.pk}" for item in activities]}


def analyze_digital_visibility(run):
    profile = getattr(run.subject, "intelligence_profile", None)
    digital = profile.digital_presence if profile else {}
    fields = {"official_website": bool(digital.get("official_website")), "ordering": bool(digital.get("ordering")), "reservations": bool(digital.get("reservations")), "contact": bool(digital.get("contact"))}
    observed = sum(fields.values())
    _create_metric(run, domain="digital_visibility", key="customer_journey_fields_observed", label="Observed digital customer journey fields", value=observed, numerator=observed, denominator=len(fields), aggregation_method="field_presence_count", units="fields", source_references=[f"restaurant:{run.subject_id}"])
    if not fields["official_website"]:
        _create_finding(run, domain="digital_visibility", title="Official website was not observed", description="An official website was not present in the permitted Phase 1 digital presence record.", classification=Finding.Classification.WEAKNESS, limitations=["This is an observation of collected data, not a comprehensive SEO audit."], confidence=Decimal("0.85"), business_implication="Verify the public customer journey before treating digital visibility as a competitive weakness.")
    return {"references": []}


def analyze_positioning(run):
    profile = getattr(run.subject, "intelligence_profile", None)
    positioning = profile.brand_positioning if profile else {}
    assessment = positioning.get("assessment") if isinstance(positioning, dict) else ""
    if not assessment:
        return {"status": AnalysisStage.Status.PARTIAL, "message": "No permitted positioning assessment was available."}
    evidence = [f"evidence:{item}" for item in positioning.get("evidence_ids", [])]
    _create_finding(run, domain="market_positioning", title="Observed subject positioning", description=assessment, classification=Finding.Classification.NEUTRAL, evidence_references=evidence, limitations=["Positioning is qualitative and should not be treated as an arbitrary competitiveness score."], confidence=Decimal("0.55"), business_implication="Use the observed positioning as a hypothesis to test against owner goals and comparable customer journeys.")
    return {"references": evidence}


def analyze_threats(run):
    _create_metric(run, domain="threats_and_change", key="historical_comparison_available", label="Historical comparable snapshots available", value_text="unknown", is_unknown=True, units="status")
    return {"status": AnalysisStage.Status.PARTIAL, "message": "Phase 1 supplied current observations but no comparable historical snapshots."}


def synthesize_recommendations(run):
    findings = list(run.findings.filter(status=Finding.Status.DRAFT).order_by("-confidence", "created_at"))
    created = []
    for finding in findings:
        if len(created) >= 5:
            break
        if finding.classification == Finding.Classification.OPPORTUNITY:
            title = f"Test: {finding.title[:190]}"
            action = "Design a small, measurable test for this observed demand signal before committing resources."
            effort, urgency = Recommendation.Effort.MEDIUM, Recommendation.Urgency.SOON
        elif finding.classification == Finding.Classification.WEAKNESS:
            title = f"Investigate: {finding.title[:190]}"
            action = "Verify the underlying customer journey and identify one low-risk corrective action."
            effort, urgency = Recommendation.Effort.LOW, Recommendation.Urgency.NOW
        else:
            continue
        recommendation, _ = Recommendation.objects.get_or_create(run=run, title=title, defaults={"action": action, "rationale": finding.description, "expected_qualitative_impact": finding.business_implication, "effort": effort, "urgency": urgency, "prerequisites": finding.limitations, "validation_required": ["Confirm the source observation remains current."], "proposed_measurement": "Define a baseline and compare the result over a stated observation period.", "confidence": finding.confidence, "priority": len(created) + 1, "evidence_references": finding.evidence_references, "status": "draft"})
        recommendation.findings.add(finding)
        created.append(recommendation)
    return {"references": [f"recommendation:{item.pk}" for item in created]}


def _valid_evidence_reference(run, reference):
    if reference.startswith("evidence:"):
        try:
            evidence_id = int(reference.split(":", 1)[1])
        except ValueError:
            return False
        from apps.competitive_analysis.models import EvidenceRecord
        return EvidenceRecord.objects.filter(pk=evidence_id, restaurant_id__in=[item.pk for item in _eligible_restaurants(run)]).exists() or run.inputs.filter(source_references__contains=[reference]).exists()
    if reference.startswith("review:"):
        try:
            review_id = int(reference.split(":", 1)[1].split(":", 1)[0])
        except ValueError:
            return False
        return Review.objects.filter(pk=review_id, restaurant_id__in=[item.pk for item in _eligible_restaurants(run)]).exists()
    if reference.startswith(("menu:", "candidate:", "coverage:", "product_match:", "review_topic:", "demand_signal:", "marketing_activity:", "restaurant:")):
        return True
    return False


def validate_run(run):
    errors = []
    for metric in run.metrics.all():
        if metric.is_unknown and (metric.value_decimal is not None or metric.value_text not in {"", "unknown"}):
            errors.append(f"Metric {metric.pk} is marked unknown but has a value.")
        if metric.value_decimal is not None and not metric.value_decimal.is_finite():
            errors.append(f"Metric {metric.pk} is not finite.")
        if metric.denominator is not None and metric.denominator < 0:
            errors.append(f"Metric {metric.pk} has a negative denominator.")
    for finding in run.findings.all():
        finding_errors = [f"Unsupported evidence reference: {reference}" for reference in finding.evidence_references if not _valid_evidence_reference(run, reference)]
        if finding.confidence is not None and not 0 <= finding.confidence <= 1:
            finding_errors.append("Confidence must be between zero and one.")
        if finding_errors:
            finding.status = Finding.Status.UNSUPPORTED
            finding.validation_errors = finding_errors
            finding.save(update_fields=["status", "validation_errors"])
            errors.extend(f"Finding {finding.pk}: {error}" for error in finding_errors)
        else:
            finding.status = Finding.Status.VALIDATED
            finding.validation_errors = []
            finding.save(update_fields=["status", "validation_errors"])
    run.validation_errors = errors
    run.coverage = {stage.name: stage.coverage for stage in run.stages.all()}
    run.save(update_fields=["validation_errors", "coverage", "updated_at"])
    return errors


def publish_run(run):
    was_partial = run.status == AnalysisRun.Status.PARTIAL
    errors = validate_run(run)
    valid_findings = run.findings.filter(status=Finding.Status.VALIDATED).count()
    if not valid_findings:
        run.status = AnalysisRun.Status.BLOCKED
        reason = "; ".join(errors[:10]) or "No validated findings were produced."
        run.error_summary = "Publication blocked: " + reason
        run.save(update_fields=["status", "error_summary", "updated_at"])
        return run
    run.findings.filter(status=Finding.Status.VALIDATED).update(status=Finding.Status.PUBLISHED)
    run.recommendations.filter(status="draft").update(status="published")
    run.status = AnalysisRun.Status.PARTIAL if errors or was_partial else AnalysisRun.Status.PUBLISHED
    run.published_at = timezone.now() if not errors else None
    run.error_summary = "; ".join(errors[:10])
    run.save(update_fields=["status", "published_at", "error_summary", "updated_at"])
    return run


def _clear_stage_outputs(run, name):
    """Make a retry of a partial stage replace its own derived records."""
    domains = {
        "menu_pricing": {"menu"},
        "customer_experience": {"customer_experience"},
        "unmet_demand": {"unmet_demand"},
        "operations": {"operations"},
        "marketing": {"marketing"},
        "digital_visibility": {"digital_visibility"},
        "market_positioning": {"market_positioning"},
        "threats_and_change": {"threats_and_change"},
    }
    if name in domains:
        Finding.objects.filter(run=run, domain__in=domains[name]).delete()
        Metric.objects.filter(run=run, domain__in=domains[name]).delete()
    if name == "menu_pricing":
        ProductMatch.objects.filter(run=run).delete()
    elif name == "customer_experience":
        ReviewTopicClassification.objects.filter(run=run).delete()
    elif name == "unmet_demand":
        DemandSignal.objects.filter(run=run).delete()
    elif name == "synthesis":
        Recommendation.objects.filter(run=run).delete()


def _stage_callbacks(run):
    return {
        "menu_pricing": lambda: analyze_menu_pricing(run),
        "customer_experience": lambda: analyze_customer_experience(run),
        "unmet_demand": lambda: analyze_unmet_demand(run),
        "operations": lambda: analyze_operations(run),
        "marketing": lambda: analyze_marketing(run),
        "digital_visibility": lambda: analyze_digital_visibility(run),
        "market_positioning": lambda: analyze_positioning(run),
        "threats_and_change": lambda: analyze_threats(run),
        "synthesis": lambda: synthesize_recommendations(run),
        "validation": lambda: {"references": [], "status": AnalysisStage.Status.COMPLETED},
    }


def _run_stage(run, stage, callback, dependencies):
    if stage.status == AnalysisStage.Status.COMPLETED:
        return stage
    if any(run.stages.filter(name=name, status__in=[AnalysisStage.Status.FAILED, AnalysisStage.Status.BLOCKED]).exists() for name in dependencies):
        stage.status = AnalysisStage.Status.SKIPPED
        stage.errors = ["Dependency did not complete."]
        stage.completed_at = timezone.now()
        stage.save(update_fields=["status", "errors", "completed_at"])
        return stage
    max_attempts = int(getattr(settings, "RESEARCH_MAX_RETRIES", 2)) + 1
    if stage.attempt_count >= max_attempts:
        stage.status = AnalysisStage.Status.FAILED
        stage.errors = ["Maximum analysis attempts reached."]
        stage.completed_at = timezone.now()
        stage.save(update_fields=["status", "errors", "completed_at"])
        return stage
    stage.status = AnalysisStage.Status.RUNNING
    stage.attempt_count += 1
    stage.started_at = timezone.now()
    stage.errors = []
    stage.save(update_fields=["status", "attempt_count", "started_at", "errors"])
    try:
        with transaction.atomic():
            if stage.attempt_count > 1:
                _clear_stage_outputs(run, stage.name)
            result = callback() or {}
            stage.status = result.get("status", AnalysisStage.Status.COMPLETED)
            stage.output_references = result.get("references", [])
            stage.coverage = result.get("coverage", {})
            if result.get("message"):
                stage.errors = [result["message"]]
    except Exception as exc:
        stage.status = AnalysisStage.Status.FAILED
        stage.errors = [str(exc)[:2000]]
    stage.completed_at = timezone.now()
    stage.save(update_fields=["status", "output_references", "coverage", "errors", "completed_at"])
    return stage


def run_analysis(run_id, *, publish=True):
    run = AnalysisRun.objects.select_related("subject", "research_job").get(pk=run_id)
    run.status = AnalysisRun.Status.RUNNING
    run.started_at = run.started_at or timezone.now()
    run.error_summary = ""
    run.save(update_fields=["status", "started_at", "error_summary", "updated_at"])
    callbacks = _stage_callbacks(run)
    for name, dependencies, _ in STAGE_DEFINITIONS:
        stage = run.stages.get(name=name)
        _run_stage(run, stage, callbacks[name], dependencies)
    failures = list(run.stages.filter(status__in=[AnalysisStage.Status.FAILED, AnalysisStage.Status.BLOCKED, AnalysisStage.Status.SKIPPED]))
    partials = run.stages.filter(status=AnalysisStage.Status.PARTIAL).exists()
    completed = run.stages.filter(status__in=[AnalysisStage.Status.COMPLETED, AnalysisStage.Status.PARTIAL]).count()
    if failures and not completed:
        run.status = AnalysisRun.Status.FAILED
    elif failures or partials:
        run.status = AnalysisRun.Status.PARTIAL
    else:
        run.status = AnalysisRun.Status.COMPLETED
    run.completed_at = timezone.now()
    run.save(update_fields=["status", "completed_at", "updated_at"])
    if publish and run.status in {AnalysisRun.Status.COMPLETED, AnalysisRun.Status.PARTIAL}:
        run = publish_run(run)
    return run
