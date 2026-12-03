import json
from datetime import timedelta
from decimal import Decimal
from math import asin, cos, radians, sin, sqrt

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.ai_engine.services.gateway import AIGateway
from apps.competitive_analysis.models import (
    CompetitorCandidate,
    DataCoverage,
    EvidenceRecord,
    ResearchJob,
    RestaurantProfile,
    RestaurantSource,
    RegionalMarket,
    WorkflowExecution,
)
from apps.competitive_analysis.services.policies import DataPolicyBlocked, require_provider_permission
from apps.competitive_analysis.services.costs import reserve_ai_budget, reserve_provider_budget
from apps.competitive_analysis.services.reviews import record_review_coverage
from apps.competitive_analysis.services.menus import discover_and_ingest_menus
from apps.competitive_analysis.services.sources import discover_restaurant_sources
from apps.competitive_analysis.services.prompts import COMPETITOR_QUALIFICATION_SYSTEM, RESTAURANT_DNA_SYSTEM
from apps.integrations.services.outscraper import OutscraperService
from apps.integrations.services.places import GooglePlacesService
from apps.restaurants.models import ExternalBusinessIdentity


DNA_SCHEMA = {
    "type": "object",
    "properties": {
        "primary_cuisine": {"type": "string"}, "secondary_cuisines": {"type": "array", "items": {"type": "string"}},
        "concept": {"type": "string"}, "service_model": {"type": "string"}, "price_position": {"type": "string"},
        "chain_status": {"type": "string"}, "meal_periods": {"type": "array", "items": {"type": "string"}},
        "revenue_channels": {"type": "array", "items": {"type": "string"}}, "audience": {"type": "string"},
        "dining_occasions": {"type": "array", "items": {"type": "string"}}, "signature_offerings": {"type": "array", "items": {"type": "string"}},
        "unique_selling_propositions": {"type": "array", "items": {"type": "string"}}, "brand_positioning": {"type": "string"},
        "evidence_ids": {"type": "array", "items": {"type": "integer"}},
    },
    "required": ["primary_cuisine", "secondary_cuisines", "concept", "service_model", "price_position", "chain_status", "meal_periods", "revenue_channels", "audience", "dining_occasions", "signature_offerings", "unique_selling_propositions", "brand_positioning", "evidence_ids"],
    "additionalProperties": False,
}

QUALIFICATION_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {"decisions": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "evidence_id": {"type": "integer"}, "classification": {"type": "string", "enum": ["direct", "indirect", "aspirational", "irrelevant", "insufficient_evidence"]},
            "rationale": {"type": "string"}, "dimensions": {"type": "object", "additionalProperties": False, "properties": {
                "geography": {"type": "string"}, "cuisine": {"type": "string"}, "price": {"type": "string"},
                "service_model": {"type": "string"}, "audience": {"type": "string"}, "dining_occasion": {"type": "string"}, "product_overlap": {"type": "string"},
            }, "required": ["geography", "cuisine", "price", "service_model", "audience", "dining_occasion", "product_overlap"]},
            "confidence": {"type": "number"}, "selected": {"type": "boolean"}, "rejection_reason": {"type": "string"},
        }, "required": ["evidence_id", "classification", "rationale", "dimensions", "confidence", "selected", "rejection_reason"],
    }}}
    , "required": ["decisions"]
}


def _execute_stage(job, name, stage, function, *, restaurant=None):
    execution, _ = WorkflowExecution.objects.get_or_create(
        job=job, workflow_name=name, restaurant=restaurant,
        defaults={"stage": stage},
    )
    if execution.status == WorkflowExecution.Status.COMPLETED and (
        name != "competitor_discovery" or execution.output_references
    ):
        return execution
    if execution.attempt_count >= int(getattr(settings, "RESEARCH_MAX_RETRIES", 2)) + 1:
        execution.status = WorkflowExecution.Status.FAILED
        execution.error_message = "Maximum workflow attempts reached."
        execution.completed_at = timezone.now()
        execution.save(update_fields=["status", "error_message", "completed_at"])
        return execution
    execution.status = WorkflowExecution.Status.RUNNING
    execution.stage = stage
    execution.attempt_count += 1
    execution.started_at = timezone.now()
    execution.error_message = ""
    execution.save()
    try:
        output = function()
        if isinstance(output, dict):
            execution.status = output.get("status", WorkflowExecution.Status.COMPLETED)
            execution.output_references = output.get("references", [])
            message = output.get("message", "")
            if execution.status == WorkflowExecution.Status.PARTIAL and message:
                execution.coverage = {**(execution.coverage or {}), "limitation": message}
                execution.error_message = ""
            else:
                execution.error_message = message
        else:
            execution.status = WorkflowExecution.Status.COMPLETED
            execution.output_references = output if isinstance(output, list) else []
    except DataPolicyBlocked as exc:
        execution.status = WorkflowExecution.Status.BLOCKED
        execution.error_message = str(exc)
    except Exception as exc:
        execution.status = WorkflowExecution.Status.FAILED
        execution.error_message = str(exc)[:2000]
    execution.completed_at = timezone.now()
    execution.save()
    return execution


def _identity_acquisition(job, restaurant):
    identity = ExternalBusinessIdentity.objects.filter(restaurant=restaurant, provider="google_places").first()
    if not identity:
        raise ValueError("Select a Google Place ID before starting research.")
    policy = require_provider_permission("google_places", "allow_store_content")
    reserve_provider_budget(job, settings.PLACES_DETAILS_ESTIMATED_COST_USD, "Google Places details")
    snapshot = GooglePlacesService().get_details(restaurant, identity.external_id)
    evidence = EvidenceRecord.objects.create(
        restaurant=restaurant, provider="google_places", source_type="place_details",
        source_reference=identity.external_id, domain="identity", observed_at=snapshot.retrieved_at,
        fact_key="place_profile", fact_value=snapshot.normalized_data,
        classification=EvidenceRecord.Classification.OBSERVED, may_store_content=policy.allow_store_content,
        may_send_to_ai=policy.allow_ai_processing, may_show_in_report=policy.allow_customer_display,
        may_retain_derived=policy.allow_derived_retention, attribution=policy.attribution,
        expires_at=snapshot.retention_expires_at,
    )
    profile, _ = RestaurantProfile.objects.get_or_create(restaurant=restaurant)
    profile.operations = {
        "hours": {
            "regular": snapshot.normalized_data.get("regular_opening_hours", {}),
            "regular_secondary": snapshot.normalized_data.get("regular_secondary_opening_hours", []),
            "current": snapshot.normalized_data.get("current_opening_hours", {}),
            "current_secondary": snapshot.normalized_data.get("current_secondary_opening_hours", []),
        },
        "service_attributes": snapshot.normalized_data.get("service_attributes", {}),
        "parking_options": snapshot.normalized_data.get("parking_options", {}),
        "payment_options": snapshot.normalized_data.get("payment_options", {}),
        "accessibility_options": snapshot.normalized_data.get("accessibility_options", {}),
        "price_level": snapshot.normalized_data.get("price_level", ""),
        "price_range": snapshot.normalized_data.get("price_range", {}),
        "classification": "observed",
        "evidence_ids": [evidence.pk],
    }
    profile.digital_presence = {
        **(profile.digital_presence or {}),
        "official_website": snapshot.normalized_data.get("website_uri", ""),
        "google_maps_uri": snapshot.normalized_data.get("google_maps_uri", ""),
        "classification": "observed",
        "evidence_ids": [evidence.pk],
    }
    profile.save(update_fields=["operations", "digital_presence", "updated_at"])
    DataCoverage.objects.update_or_create(restaurant=restaurant, job=job, domain="identity", defaults={
        "attempted": True, "source_discovered": True, "content_accessible": True,
        "extraction_succeeded": True, "required_fields_available": list(snapshot.normalized_data),
        "freshness_at": snapshot.retrieved_at,
    })
    DataCoverage.objects.update_or_create(restaurant=restaurant, job=job, domain="operations", defaults={
        "attempted": True, "source_discovered": True, "content_accessible": True,
        "extraction_succeeded": True, "required_fields_available": ["hours", "service_attributes", "price_level"],
        "freshness_at": snapshot.retrieved_at,
    })
    return [f"evidence:{evidence.pk}"]


def _source_discovery(job, restaurant):
    sources = discover_restaurant_sources(restaurant, job=job)
    return [f"source:{source.pk}" for source in sources]


def _distance_meters(latitude_a, longitude_a, latitude_b, longitude_b):
    if None in {latitude_a, longitude_a, latitude_b, longitude_b}:
        return None
    earth_radius = 6_371_000
    lat1, lat2 = radians(float(latitude_a)), radians(float(latitude_b))
    dlat = radians(float(latitude_b) - float(latitude_a))
    dlon = radians(float(longitude_b) - float(longitude_a))
    a = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
    return round(2 * earth_radius * asin(sqrt(a)))


def _review_acquisition(job, restaurant):
    identity = ExternalBusinessIdentity.objects.get(restaurant=restaurant, provider="google_places")
    review_policy = require_provider_permission("outscraper", "allow_store_content")
    if not review_policy.allow_derived_retention:
        raise DataPolicyBlocked("Review acquisition requires permission to retain derived coverage metrics.")
    reserve_provider_budget(job, settings.OUTSCRAPER_ESTIMATED_COST_USD, "Outscraper reviews")
    period_days = int(job.configuration.get("review_period_days", 90))
    from datetime import date, timedelta
    end_date = date.today()
    start_date = end_date - timedelta(days=period_days)
    reviews = OutscraperService().get_reviews(
        restaurant, identity.external_id,
        limit=min(int(job.configuration.get("max_reviews", settings.RESEARCH_MAX_REVIEWS)), settings.RESEARCH_MAX_REVIEWS),
        start_date=start_date, end_date=end_date,
    )
    acquisition = record_review_coverage(restaurant, period_days=period_days, limit=min(int(job.configuration.get("max_reviews", settings.RESEARCH_MAX_REVIEWS)), settings.RESEARCH_MAX_REVIEWS), job=job)
    coverage = DataCoverage.objects.update_or_create(restaurant=restaurant, job=job, domain="reputation", defaults={
        "attempted": True, "source_discovered": True, "content_accessible": True,
        "extraction_succeeded": bool(reviews), "required_fields_available": ["rating", "published_at"],
        "missing_fields": [] if reviews else ["reviews"], "freshness_at": timezone.now(),
    })[0]
    references = [f"coverage:{coverage.pk}", f"review_acquisition:{acquisition.pk}"]
    if acquisition.reviews_retrieved == 0:
        return {"status": WorkflowExecution.Status.PARTIAL, "references": references, "message": "No reviews in the requested period were returned."}
    return references


def _restaurant_dna(job, restaurant):
    evidence = list(EvidenceRecord.objects.filter(restaurant=restaurant, may_send_to_ai=True, may_retain_derived=True, fact_value__isnull=False).order_by("-observed_at")[:100])
    if not evidence:
        raise DataPolicyBlocked("No evidence is currently permitted for AI processing.")
    material = [{"id": item.pk, "domain": item.domain, "key": item.fact_key, "value": item.fact_value, "classification": item.classification} for item in evidence]
    prompt = json.dumps(material, ensure_ascii=False)
    reserve_ai_budget(job, prompt)
    result = AIGateway().generate(
        prompt, task_category="structured",
        system_instruction=RESTAURANT_DNA_SYSTEM,
        response_schema=DNA_SCHEMA, restaurant=restaurant,
    )
    data = result.get("structured_output")
    if not isinstance(data, dict):
        raise ValueError("AI provider did not return a valid structured profile.")
    allowed_ids = {item.pk for item in evidence}
    claimed = set(data.get("evidence_ids", []))
    if not claimed.issubset(allowed_ids):
        raise ValueError("AI response referenced evidence outside the supplied records.")
    if not claimed:
        raise ValueError("AI response must cite at least one supplied evidence record.")
    profile, _ = RestaurantProfile.objects.get_or_create(restaurant=restaurant)
    profile.primary_cuisine = data["primary_cuisine"]
    profile.secondary_cuisines = data["secondary_cuisines"]
    profile.concept = data["concept"]
    profile.service_model = data["service_model"]
    profile.price_position = data["price_position"]
    profile.chain_status = data["chain_status"]
    profile.dna = {**data, "evidence_ids": sorted(claimed)}
    profile.brand_positioning = {"assessment": data["brand_positioning"], "classification": "inferred", "evidence_ids": sorted(claimed)}
    profile.save()
    return [f"profile:{profile.pk}"]


def _menu_acquisition(job, restaurant):
    menus = discover_and_ingest_menus(restaurant, job=job)
    references = [f"menu:{menu.pk}" for menu in menus]
    if not menus:
        return {"status": WorkflowExecution.Status.PARTIAL, "references": references, "message": "No menu items were extracted from accessible sources."}
    return references


def _marketing_research(job, restaurant):
    sources = list(RestaurantSource.objects.filter(restaurant=restaurant, source_type__in=["social_media", "official_website"]).values("source_type", "url", "is_authoritative"))
    profile, _ = RestaurantProfile.objects.get_or_create(restaurant=restaurant)
    profile.marketing = {"sources": sources, "activities": [], "classification": "not_collected", "evidence_ids": []}
    profile.save(update_fields=["marketing", "updated_at"])
    coverage = DataCoverage.objects.update_or_create(restaurant=restaurant, job=job, domain="marketing", defaults={
        "attempted": True, "source_discovered": bool(sources), "content_accessible": False,
        "extraction_succeeded": False, "required_fields_available": ["source_urls"] if sources else [],
        "missing_fields": ["promotions", "events", "social_activity"],
        "limitation": "Public source URLs were recorded; structured promotion and activity extraction is not enabled in this Phase 1 connector.",
        "freshness_at": timezone.now(),
    })[0]
    return {"status": WorkflowExecution.Status.PARTIAL, "references": [f"coverage:{coverage.pk}"], "message": coverage.limitation}


def _regional_market_research(job, restaurant):
    if not restaurant.city:
        coverage = DataCoverage.objects.update_or_create(restaurant=restaurant, job=job, domain="regional_market", defaults={
            "attempted": True, "source_discovered": False, "content_accessible": False,
            "extraction_succeeded": False, "missing_fields": ["city_or_geography"],
            "limitation": "A city or explicit geography is required before regional research can run.",
            "freshness_at": timezone.now(),
        })[0]
        return {"status": WorkflowExecution.Status.PARTIAL, "references": [f"coverage:{coverage.pk}"], "message": coverage.limitation}
    market, _ = RegionalMarket.objects.get_or_create(
        name=restaurant.city, geography_type="city", publication_year=None,
        defaults={"geography_reference": f"{restaurant.city}, {restaurant.region}".strip(", ")},
    )
    coverage = DataCoverage.objects.update_or_create(restaurant=restaurant, job=job, domain="regional_market", defaults={
        "attempted": True, "source_discovered": False, "content_accessible": False,
        "extraction_succeeded": False, "missing_fields": ["population", "income", "employers", "events"],
        "limitation": "Regional market container created; no authoritative demographic or commercial dataset connector is enabled yet.",
        "freshness_at": timezone.now(),
    })[0]
    return {"status": WorkflowExecution.Status.PARTIAL, "references": [f"regional_market:{market.pk}", f"coverage:{coverage.pk}"], "message": coverage.limitation}


def _competitor_search(job, restaurant):
    policy = require_provider_permission("google_places", "allow_store_content")
    profile = RestaurantProfile.objects.filter(restaurant=restaurant).first()
    if not profile:
        raise ValueError("Restaurant DNA must be available before competitor discovery.")
    queries = [f"{cuisine} {profile.concept} near {restaurant.city or restaurant.address}" for cuisine in ([profile.primary_cuisine] + profile.secondary_cuisines[:2]) if cuisine]
    queries = list(dict.fromkeys(queries))[:3]
    if not queries:
        return {
            "status": WorkflowExecution.Status.PARTIAL,
            "message": "Competitor search is waiting for the subject's cuisine from the restaurant profile.",
        }
    results = []
    for query in queries:
        reserve_provider_budget(job, settings.PLACES_TEXT_SEARCH_ESTIMATED_COST_USD, "Google Places text search")
        results.extend(GooglePlacesService().search_text(query, max_results=min(10, settings.RESEARCH_MAX_CANDIDATES)))
    unique = {}
    for result in results:
        place_id = result.get("id", "").removeprefix("places/")
        if not place_id or place_id == ExternalBusinessIdentity.objects.filter(restaurant=restaurant, provider="google_places").values_list("external_id", flat=True).first():
            continue
        unique.setdefault(place_id, result)
        if len(unique) >= settings.RESEARCH_MAX_CANDIDATES:
            break
    candidates = []
    for place_id, result in unique.items():
        name = (result.get("displayName") or {}).get("text", "")
        if result.get("businessStatus") == "CLOSED_PERMANENTLY":
            continue
        if not name:
            continue
        location = result.get("location") or {}
        distance = _distance_meters(restaurant.latitude, restaurant.longitude, location.get("latitude"), location.get("longitude"))
        if distance is not None and distance > settings.RESEARCH_MAX_DISCOVERY_DISTANCE_METERS:
            continue
        candidate, _ = CompetitorCandidate.objects.update_or_create(
            job=job, provider="google_places", external_id=place_id,
            defaults={
                "name": name, "address": result.get("formattedAddress", ""), "distance_meters": distance,
                "content_expires_at": None if policy.allow_indefinite_retention else timezone.now() + timedelta(days=policy.retention_days),
                "may_retain_derived": policy.allow_derived_retention,
            },
        )
        evidence, _ = EvidenceRecord.objects.get_or_create(
            restaurant=None, provider="google_places", source_reference=place_id, domain="competitor_discovery",
            defaults={"source_type": "text_search", "observed_at": timezone.now(), "classification": EvidenceRecord.Classification.OBSERVED,
                      "verification_status": EvidenceRecord.Verification.UNREVIEWED,
                      "fact_key": "candidate", "fact_value": result,
                      "may_store_content": True, "may_send_to_ai": policy.allow_ai_processing,
                      "may_show_in_report": policy.allow_customer_display, "may_retain_derived": policy.allow_derived_retention,
                      "attribution": policy.attribution},
        )
        candidate.evidence.add(evidence)
        candidates.append(f"candidate:{candidate.pk}")
    if not candidates:
        return {
            "status": WorkflowExecution.Status.PARTIAL,
            "message": "Google Places returned no eligible competitors for the subject.",
        }
    return candidates


def _qualify_competitors(job, restaurant):
    if not job.candidates.exists():
        return {
            "status": WorkflowExecution.Status.PARTIAL,
            "message": "Competitor qualification is waiting for discovery to supply candidates.",
        }
    profile = RestaurantProfile.objects.filter(restaurant=restaurant).first()
    candidates = list(job.candidates.prefetch_related("evidence").all()[:settings.RESEARCH_MAX_CANDIDATES])
    evidence = [record for candidate in candidates for record in candidate.evidence.all() if record.may_send_to_ai and record.may_retain_derived and record.fact_value]
    if not profile or not candidates or not evidence:
        raise ValueError("Subject profile, candidates, and AI-permitted evidence are required.")
    prompt = json.dumps({"subject": profile.dna, "candidates": [{"evidence_id": record.pk, **record.fact_value} for record in evidence]}, ensure_ascii=False)
    reserve_ai_budget(job, prompt)
    result = AIGateway().generate(
        prompt,
        task_category="structured",
        system_instruction=COMPETITOR_QUALIFICATION_SYSTEM,
        response_schema=QUALIFICATION_SCHEMA, restaurant=restaurant,
    )
    data = result.get("structured_output")
    if not isinstance(data, dict):
        raise ValueError("AI provider did not return valid competitor qualification records.")
    allowed = {record.pk for record in evidence}
    max_selected = min(int(job.configuration.get("max_competitors", settings.RESEARCH_MAX_COMPETITORS)), settings.RESEARCH_MAX_COMPETITORS)
    selected_count = 0
    seen_evidence = set()
    for decision in data.get("decisions", []):
        evidence_id = decision.get("evidence_id")
        if evidence_id not in allowed:
            raise ValueError("AI response referenced evidence outside the supplied records.")
        if evidence_id in seen_evidence:
            raise ValueError("AI response returned duplicate decisions for the same evidence record.")
        seen_evidence.add(evidence_id)
        if decision["classification"] not in CompetitorCandidate.Classification.values:
            raise ValueError("AI response returned an unsupported competitor classification.")
        confidence = Decimal(str(decision["confidence"]))
        if not confidence.is_finite() or confidence < 0 or confidence > 1:
            raise ValueError("AI response confidence must be between zero and one.")
        record = next(item for item in evidence if item.pk == evidence_id)
        candidate = next((item for item in candidates if item.evidence.filter(pk=evidence_id).exists()), None)
        if not candidate:
            continue
        is_selected = bool(decision.get("selected")) and decision["classification"] in {"direct", "indirect", "aspirational"} and selected_count < max_selected
        selected_count += int(is_selected)
        candidate.classification = decision["classification"]
        candidate.rationale = decision["rationale"][:4000]
        candidate.comparison_dimensions = decision["dimensions"]
        candidate.confidence = confidence
        candidate.selected = is_selected
        candidate.rejection_reason = decision["rejection_reason"][:300] if not is_selected else ""
        candidate.save()
    return [f"candidate:{candidate.pk}" for candidate in candidates]


def run_research_job(job_id):
    """Run independent, retryable stages; completed stages remain idempotent."""
    job = ResearchJob.objects.select_related("subject").get(pk=job_id)
    job.status = ResearchJob.Status.RUNNING
    job.started_at = job.started_at or timezone.now()
    job.error_summary = ""
    job.save()
    subject = job.subject
    stages = [
        ("subject_identity_acquisition", 2, lambda: _identity_acquisition(job, subject)),
        ("subject_source_discovery", 2, lambda: _source_discovery(job, subject)),
        ("review_acquisition", 2, lambda: _review_acquisition(job, subject)),
        ("menu_acquisition", 2, lambda: _menu_acquisition(job, subject)),
        ("marketing_research", 2, lambda: _marketing_research(job, subject)),
        ("regional_market_research", 2, lambda: _regional_market_research(job, subject)),
        ("restaurant_dna", 3, lambda: _restaurant_dna(job, subject)),
        ("competitor_discovery", 4, lambda: _competitor_search(job, subject)),
        ("competitor_qualification", 5, lambda: _qualify_competitors(job, subject)),
    ]
    for name, number, callback in stages:
        job.current_stage = name
        job.save(update_fields=["current_stage", "updated_at"])
        _execute_stage(job, name, number, callback, restaurant=subject)
    _acquire_selected_competitors(job)
    executions = list(job.executions.all())
    failures = [item for item in executions if item.status in {WorkflowExecution.Status.FAILED, WorkflowExecution.Status.BLOCKED}]
    partials = [item for item in executions if item.status == WorkflowExecution.Status.PARTIAL]
    complete = [item for item in executions if item.status == WorkflowExecution.Status.COMPLETED]
    if failures and (complete or partials):
        job.status = ResearchJob.Status.PARTIAL
        job.error_summary = "; ".join(f"{item.workflow_name}: {item.error_message}" for item in failures)[:4000]
    elif failures:
        if all(item.status == WorkflowExecution.Status.BLOCKED for item in failures):
            job.status = ResearchJob.Status.BLOCKED
        else:
            job.status = ResearchJob.Status.FAILED
        job.error_summary = "; ".join(f"{item.workflow_name}: {item.error_message}" for item in failures)[:4000]
    elif partials:
        job.status = ResearchJob.Status.PARTIAL
        job.error_summary = ""
    else:
        job.status = ResearchJob.Status.COMPLETED
    job.coverage = {row.domain: {"attempted": row.attempted, "accessible": row.content_accessible, "extracted": row.extraction_succeeded} for row in DataCoverage.objects.filter(job=job)}
    job.completed_at = timezone.now()
    job.save()
    return job


def _acquire_selected_competitors(job):
    from apps.restaurants.models import Restaurant

    selected = list(job.candidates.filter(selected=True).order_by("-confidence")[:settings.RESEARCH_MAX_COMPETITORS])
    for candidate in selected:
        identity = ExternalBusinessIdentity.objects.filter(provider="google_places", external_id=candidate.external_id).select_related("restaurant").first()
        if identity:
            restaurant = identity.restaurant
            if restaurant.organization_id != job.subject.organization_id:
                candidate.selected = False
                candidate.rejection_reason = "Existing restaurant record belongs to another organization."
                candidate.save(update_fields=["selected", "rejection_reason"])
                continue
        else:
            restaurant = candidate.restaurant
            if not restaurant:
                restaurant = Restaurant.objects.create(
                    organization=job.subject.organization, name=candidate.name,
                    address=candidate.address, city=job.subject.city, region=job.subject.region,
                    created_by=job.initiated_by,
                )
                candidate.restaurant = restaurant
                candidate.save(update_fields=["restaurant"])
            ExternalBusinessIdentity.objects.get_or_create(restaurant=restaurant, provider="google_places", external_id=candidate.external_id, defaults={"selected_at": timezone.now()})
        job.current_stage = f"competitor_acquisition_{candidate.pk}"
        job.save(update_fields=["current_stage", "updated_at"])
        _execute_stage(job, f"competitor_identity_{candidate.pk}", 6, lambda r=restaurant: _identity_acquisition(job, r), restaurant=restaurant)
        _execute_stage(job, f"competitor_sources_{candidate.pk}", 6, lambda r=restaurant: _source_discovery(job, r), restaurant=restaurant)
        _execute_stage(job, f"competitor_reviews_{candidate.pk}", 6, lambda r=restaurant: _review_acquisition(job, r), restaurant=restaurant)
        _execute_stage(job, f"competitor_menus_{candidate.pk}", 6, lambda r=restaurant: _menu_acquisition(job, r), restaurant=restaurant)
