"""In-process tool registry. Keep this interface independent of MCP transport."""
from dataclasses import dataclass
from typing import Callable
from uuid import uuid4
from django.utils import timezone
from apps.context_tools.models import ToolInvocation
from apps.restaurants.models import PlaceSnapshot, Restaurant, Review
from apps.competitive_analysis.models import AnalysisRun
from apps.activity.models import ActivityEvent

@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    input_schema: dict
    output_schema: dict
    permission_requirements: tuple[str, ...]
    data_source: str
    estimated_cost_usd: float
    freshness: str
    execute: Callable

class ToolRegistry:
    def __init__(self):
        self._tools = {}

    def register(self, definition):
        if definition.name in self._tools:
            raise ValueError(f"Tool already registered: {definition.name}")
        self._tools[definition.name] = definition

    def get(self, name):
        return self._tools[name]

    def all(self):
        return list(self._tools.values())

    def record_opened(self, name, *, user=None, organization=None, restaurant=None, request_id=None):
        self.get(name)
        ActivityEvent.objects.create(event_type="tool_opened", user=user if user and user.is_authenticated else None, organization=organization, restaurant=restaurant, object_type="ContextTool", object_id=name, request_id=request_id or str(uuid4()))

    def invoke(self, name, inputs, *, user=None, organization=None):
        tool = self.get(name)
        if not isinstance(inputs, dict):
            raise ValueError("Tool input must be a JSON object.")
        schema = tool.input_schema
        allowed = set(schema.get("properties", {}))
        missing = set(schema.get("required", [])) - set(inputs)
        extra = set(inputs) - allowed
        if missing or extra:
            raise ValueError(f"Invalid tool input; missing={sorted(missing)}, extra={sorted(extra)}")
        if tool.permission_requirements:
            if not user or not user.is_authenticated:
                raise PermissionError("This tool requires an authenticated user.")
            if not organization or "organization_member" in tool.permission_requirements and not user.organization_memberships.filter(organization=organization).exists():
                raise PermissionError("User is not a member of this organization.")
            restaurant_id = inputs.get("restaurant_id")
            if restaurant_id and not Restaurant.objects.filter(pk=restaurant_id, organization=organization).exists():
                raise PermissionError("Restaurant is outside this organization.")
            analysis_run_id = inputs.get("analysis_run_id")
            if analysis_run_id:
                run = AnalysisRun.objects.filter(pk=analysis_run_id).select_related("subject__organization").first()
                if not run or run.subject.organization_id != organization.pk:
                    raise PermissionError("Analysis run is outside this organization.")
        request_id = str(uuid4())
        invocation = ToolInvocation.objects.create(request_id=request_id, tool_name=name, user=user if user and user.is_authenticated else None, organization=organization, input_data=inputs, data_source=tool.data_source, estimated_cost_usd=tool.estimated_cost_usd)
        try:
            result = tool.execute(inputs)
            invocation.status = "succeeded"
            invocation.output_summary = str(result)[:500]
            invocation.completed_at = timezone.now()
            invocation.save()
            ActivityEvent.objects.create(event_type="tool_executed", user=user if user and user.is_authenticated else None, organization=organization, restaurant=Restaurant.objects.filter(pk=inputs.get("restaurant_id")).first(), object_type="ToolInvocation", object_id=str(invocation.pk), request_id=request_id, metadata={"tool_name": name, "data_source": tool.data_source})
            return result
        except Exception as exc:
            invocation.status, invocation.error_message = "failed", str(exc)[:2000]
            invocation.completed_at = timezone.now()
            invocation.save()
            ActivityEvent.objects.create(event_type="error", user=user if user and user.is_authenticated else None, organization=organization, request_id=request_id, metadata={"tool_name": name, "message": str(exc)[:300]})
            raise

registry = ToolRegistry()

def _restaurant(inputs):
    item = Restaurant.objects.get(pk=inputs["restaurant_id"])
    return {"id": item.pk, "name": item.name, "address": item.address, "city": item.city, "region": item.region, "phone": item.phone, "website": item.website, "cuisine": item.cuisine}

def _place(inputs):
    from django.db.models import Q
    from apps.competitive_analysis.services.policies import DataPolicyBlocked, require_provider_permission

    item = Restaurant.objects.get(pk=inputs["restaurant_id"])
    try:
        require_provider_permission("google_places", "allow_customer_display")
    except DataPolicyBlocked:
        return None
    now = timezone.now()
    snapshot = item.place_snapshots.filter(Q(retention_expires_at__isnull=True) | Q(retention_expires_at__gt=now)).order_by("-retrieved_at").first()
    if not snapshot:
        return None
    return {
        "restaurant_id": item.pk,
        "place_id": snapshot.place_id,
        "data": snapshot.normalized_data,
        "retrieved_at": snapshot.retrieved_at.isoformat(),
        "fresh": bool(snapshot.expires_at and snapshot.expires_at > now),
    }

def _reviews(inputs):
    from apps.competitive_analysis.services.policies import DataPolicyBlocked, require_provider_permission

    item = Restaurant.objects.get(pk=inputs["restaurant_id"])
    try:
        require_provider_permission("outscraper", "allow_customer_display")
    except DataPolicyBlocked:
        return []
    return [{"rating": str(review.rating) if review.rating is not None else None, "text": review.text, "published_at": review.published_at.isoformat() if review.published_at else None, "provider": review.provider} for review in item.reviews.filter(content_expires_at__gt=timezone.now()).order_by("-published_at")[:inputs.get("limit", 20)]]

def _intelligence_profile(inputs):
    item = Restaurant.objects.get(pk=inputs["restaurant_id"])
    profile = getattr(item, "intelligence_profile", None)
    return {"restaurant_id": item.pk, "dna": profile.dna, "operations": profile.operations, "marketing": profile.marketing, "digital_presence": profile.digital_presence, "brand_positioning": profile.brand_positioning} if profile else None

def _restaurant_operations(inputs):
    item = Restaurant.objects.get(pk=inputs["restaurant_id"])
    profile = getattr(item, "intelligence_profile", None)
    return profile.operations if profile else None

def _restaurant_marketing(inputs):
    from django.db.models import Q
    from apps.competitive_analysis.models import MarketingActivity
    item = Restaurant.objects.get(pk=inputs["restaurant_id"])
    rows = MarketingActivity.objects.filter(restaurant=item, evidence__may_show_in_report=True).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now())).order_by("-observed_at")[:inputs.get("limit", 50)]
    return [{"activity_type": row.activity_type, "title": row.title, "description": row.description, "source_url": row.source_url, "starts_at": row.starts_at.isoformat() if row.starts_at else None, "ends_at": row.ends_at.isoformat() if row.ends_at else None, "recurrence": row.recurrence, "terms": row.terms, "status": row.status} for row in rows]

def _restaurant_digital_presence(inputs):
    item = Restaurant.objects.get(pk=inputs["restaurant_id"])
    profile = getattr(item, "intelligence_profile", None)
    if not profile:
        return None
    return profile.digital_presence

def _restaurant_positioning(inputs):
    item = Restaurant.objects.get(pk=inputs["restaurant_id"])
    profile = getattr(item, "intelligence_profile", None)
    return profile.brand_positioning if profile else None

def _regional_market(inputs):
    from apps.competitive_analysis.models import RegionalMarket
    item = RegionalMarket.objects.filter(pk=inputs.get("market_id")).first() if inputs.get("market_id") else RegionalMarket.objects.filter(name__iexact=inputs.get("name", "")).first()
    if not item:
        return None
    return {"id": item.pk, "name": item.name, "geography_type": item.geography_type, "geography_reference": item.geography_reference, "publication_year": item.publication_year, "statistics": item.statistics}

def _competitor_relationships(inputs):
    from apps.competitive_analysis.models import CompetitorCandidate
    item = Restaurant.objects.get(pk=inputs["restaurant_id"])
    candidates = CompetitorCandidate.objects.filter(job__subject=item).order_by("-selected", "-confidence")[:inputs.get("limit", 50)]
    return [{"job_id": str(row.job_id), "name": row.name, "address": row.address, "classification": row.classification, "selected": row.selected, "confidence": str(row.confidence) if row.confidence is not None else None, "rationale": row.rationale, "comparison_dimensions": row.comparison_dimensions, "rejection_reason": row.rejection_reason} for row in candidates]

def _intelligence_menu(inputs):
    from django.db.models import Q
    item = Restaurant.objects.get(pk=inputs["restaurant_id"])
    menus = item.intelligence_menus.filter(source_evidence__may_show_in_report=True).filter(Q(source_evidence__expires_at__isnull=True) | Q(source_evidence__expires_at__gt=timezone.now())).prefetch_related("items").order_by("-observed_at")[:inputs.get("limit", 10)]
    return [{"id": menu.pk, "source_url": menu.source_url, "sales_channel": menu.sales_channel, "observed_at": menu.observed_at.isoformat(), "items": [{"name": row.original_name, "price": str(row.base_price) if row.base_price is not None else None, "section": row.section, "modifiers": row.modifiers} for row in menu.items.all()]} for menu in menus]

def _intelligence_evidence(inputs):
    from django.db.models import Q
    from apps.competitive_analysis.models import EvidenceRecord
    item = Restaurant.objects.get(pk=inputs["restaurant_id"])
    return list(EvidenceRecord.objects.filter(restaurant=item, may_show_in_report=True).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now())).values("id", "provider", "domain", "source_url", "source_reference", "fact_key", "fact_value", "classification", "verification_status", "observed_at")[:inputs.get("limit", 100)])

def _intelligence_coverage(inputs):
    from apps.competitive_analysis.models import DataCoverage
    item = Restaurant.objects.get(pk=inputs["restaurant_id"])
    return list(DataCoverage.objects.filter(restaurant=item).values("domain", "attempted", "source_discovered", "content_accessible", "extraction_succeeded", "required_fields_available", "missing_fields", "conflicting_fields", "limitation", "freshness_at"))

def _menus(inputs):
    from apps.documents.models import UploadedDocument
    documents = UploadedDocument.objects.filter(restaurant_id=inputs["restaurant_id"], document_type="menu").order_by("-uploaded_at")[:inputs.get("limit", 10)]
    return [{"name": doc.original_name, "uploaded_at": doc.uploaded_at.isoformat(), "metadata": doc.metadata} for doc in documents]

def _user_information(inputs):
    from apps.documents.models import ExtractedFact
    facts = ExtractedFact.objects.filter(restaurant_id=inputs["restaurant_id"], verified_by_user=True).order_by("-extracted_at")
    return [{"key": fact.key, "value": fact.value, "source_excerpt": fact.source_excerpt} for fact in facts[:inputs.get("limit", 50)]]


def _analysis_run(inputs):
    from apps.competitive_analysis.models import AnalysisStage, Finding, Recommendation
    run = AnalysisRun.objects.get(pk=inputs["analysis_run_id"])
    return {
        "id": str(run.pk), "status": run.status, "subject_id": run.subject_id,
        "research_job_id": str(run.research_job_id), "competitor_cohort": run.competitor_cohort,
        "effective_observation_date": run.effective_observation_date.isoformat() if run.effective_observation_date else None,
        "review_start": run.review_start.isoformat() if run.review_start else None,
        "review_end": run.review_end.isoformat() if run.review_end else None,
        "coverage": run.coverage, "validation_errors": run.validation_errors,
        "stages": list(AnalysisStage.objects.filter(run=run).values("name", "status", "attempt_count", "errors", "coverage")),
        "finding_count": Finding.objects.filter(run=run).count(),
        "recommendation_count": Recommendation.objects.filter(run=run).count(),
    }


def _analysis_items(inputs):
    from apps.competitive_analysis.models import ProductMatch
    run = AnalysisRun.objects.get(pk=inputs["analysis_run_id"])
    return list(ProductMatch.objects.filter(run=run).select_related("subject_item", "competitor_item", "competitor").values(
        "id", "subject_item__original_name", "competitor_item__original_name", "competitor__name",
        "match_type", "rationale", "confidence", "subject_price", "competitor_price", "source_references",
    )[:inputs.get("limit", 100)])


def _analysis_benchmarks(inputs):
    from apps.competitive_analysis.models import Metric
    run = AnalysisRun.objects.get(pk=inputs["analysis_run_id"])
    return list(Metric.objects.filter(run=run, domain="menu").values("key", "label", "value_decimal", "value_text", "is_unknown", "numerator", "denominator", "aggregation_method", "eligible_cohort", "units", "source_references"))


def _analysis_reviews(inputs):
    from apps.competitive_analysis.models import Metric, ReviewTopicClassification
    run = AnalysisRun.objects.get(pk=inputs["analysis_run_id"])
    return {
        "metrics": list(Metric.objects.filter(run=run, domain="customer_experience").values("key", "label", "value_decimal", "value_text", "is_unknown", "numerator", "denominator", "eligible_cohort", "units", "source_references")),
        "topics": list(ReviewTopicClassification.objects.filter(run=run).values("review_id", "topic", "subtopic", "sentiment", "mentioned_product", "explicit_request", "service_channel", "occasion", "confidence", "evidence_references")),
    }


def _analysis_demand(inputs):
    from apps.competitive_analysis.models import DemandSignal
    run = AnalysisRun.objects.get(pk=inputs["analysis_run_id"])
    return list(DemandSignal.objects.filter(run=run).values("id", "request_text", "normalized_request", "category", "signal_type", "unique_review_count", "restaurant_count", "supply_status", "evidence_references", "limitations", "confidence", "classification"))


def _analysis_operations(inputs):
    from apps.competitive_analysis.models import Metric
    run = AnalysisRun.objects.get(pk=inputs["analysis_run_id"])
    return list(Metric.objects.filter(run=run, domain="operations").values("key", "label", "value_decimal", "value_text", "is_unknown", "numerator", "denominator", "eligible_cohort", "units", "source_references"))


def _analysis_findings(inputs):
    from apps.competitive_analysis.models import Finding
    run = AnalysisRun.objects.get(pk=inputs["analysis_run_id"])
    rows = Finding.objects.filter(run=run).order_by("domain", "-confidence")[:inputs.get("limit", 100)]
    return list(rows.values("id", "domain", "title", "description", "classification", "subject_metric_id", "benchmark_metric_id", "units", "population", "period_start", "period_end", "sample_size", "denominator", "coverage", "evidence_references", "limitations", "confidence", "business_implication", "status"))


def _analysis_recommendations(inputs):
    from apps.competitive_analysis.models import Recommendation
    run = AnalysisRun.objects.get(pk=inputs["analysis_run_id"])
    return list(Recommendation.objects.filter(run=run).order_by("priority").values("id", "title", "action", "rationale", "expected_qualitative_impact", "effort", "urgency", "prerequisites", "validation_required", "proposed_measurement", "confidence", "priority", "evidence_references", "status"))


def _analysis_coverage(inputs):
    from apps.competitive_analysis.models import AnalysisInput, AnalysisStage
    run = AnalysisRun.objects.get(pk=inputs["analysis_run_id"])
    return {"run": {"status": run.status, "coverage": run.coverage, "validation_errors": run.validation_errors}, "stages": list(AnalysisStage.objects.filter(run=run).values("name", "status", "coverage", "errors")), "inputs": list(AnalysisInput.objects.filter(run=run).values("input_type", "object_type", "object_id", "version_reference", "availability", "observed_at", "expires_at"))}

_id_schema = {"type": "object", "properties": {"restaurant_id": {"type": "integer"}}, "required": ["restaurant_id"], "additionalProperties": False}
_output_schema = {"type": "object", "additionalProperties": True}
registry.register(ToolDefinition("get_restaurant_profile", "Return normalized restaurant profile fields.", _id_schema, _output_schema, ("organization_member",), "restaurant_database", 0, "live database", _restaurant))
registry.register(ToolDefinition("get_google_places_information", "Return the latest stored Google Places snapshot.", _id_schema, _output_schema, ("organization_member",), "google_places", 0, "snapshot retrieval time", _place))
registry.register(ToolDefinition("get_recent_reviews", "Return stored recent restaurant reviews.", _id_schema, {"type": "array", "items": _output_schema}, ("organization_member",), "review_database", 0, "review retrieval time", _reviews))
registry.register(ToolDefinition("get_uploaded_menus", "Return metadata for uploaded restaurant menus.", _id_schema, {"type": "array", "items": _output_schema}, ("organization_member",), "document_database", 0, "upload time", _menus))
registry.register(ToolDefinition("get_user_provided_information", "Return facts explicitly verified by the user.", _id_schema, {"type": "array", "items": _output_schema}, ("organization_member",), "user_submissions", 0, "verification time", _user_information))
registry.register(ToolDefinition("get_restaurant_intelligence_profile", "Return the latest stored structured restaurant intelligence profile.", _id_schema, _output_schema, ("organization_member",), "restaurant_intelligence", 0, "profile update time", _intelligence_profile))
registry.register(ToolDefinition("get_restaurant_operations", "Return observed hours and operational attributes.", _id_schema, _output_schema, ("organization_member",), "restaurant_intelligence", 0, "operations observation time", _restaurant_operations))
registry.register(ToolDefinition("get_restaurant_marketing", "Return stored public marketing activities.", _id_schema, {"type": "array", "items": _output_schema}, ("organization_member",), "restaurant_intelligence", 0, "marketing observation time", _restaurant_marketing))
registry.register(ToolDefinition("get_restaurant_digital_presence", "Return discovered official, ordering, reservation, menu, and social sources.", _id_schema, _output_schema, ("organization_member",), "restaurant_intelligence", 0, "source discovery time", _restaurant_digital_presence))
registry.register(ToolDefinition("get_restaurant_positioning", "Return evidence-linked brand positioning assessment.", _id_schema, _output_schema, ("organization_member",), "restaurant_intelligence", 0, "positioning update time", _restaurant_positioning))
registry.register(ToolDefinition("get_regional_market", "Return a stored regional market record by id or exact name.", {"type": "object", "properties": {"market_id": {"type": "integer"}, "name": {"type": "string"}}, "additionalProperties": False}, _output_schema, ("organization_member",), "regional_market_database", 0, "market update time", _regional_market))
registry.register(ToolDefinition("get_competitor_relationships", "Return stored candidate and qualification relationships for a restaurant.", _id_schema, {"type": "array", "items": _output_schema}, ("organization_member",), "restaurant_intelligence", 0, "qualification update time", _competitor_relationships))
registry.register(ToolDefinition("get_restaurant_menu", "Return menus permitted for customer display.", _id_schema, {"type": "array", "items": _output_schema}, ("organization_member",), "restaurant_intelligence", 0, "menu observation time", _intelligence_menu))
registry.register(ToolDefinition("get_restaurant_evidence", "Return evidence permitted for customer display.", _id_schema, {"type": "array", "items": _output_schema}, ("organization_member",), "restaurant_intelligence", 0, "evidence observation time", _intelligence_evidence))
registry.register(ToolDefinition("get_intelligence_coverage", "Return observed collection coverage by intelligence domain.", _id_schema, {"type": "array", "items": _output_schema}, ("organization_member",), "restaurant_intelligence", 0, "coverage update time", _intelligence_coverage))

_analysis_schema = {"type": "object", "properties": {"analysis_run_id": {"type": "string"}}, "required": ["analysis_run_id"], "additionalProperties": False}
_analysis_array_schema = {"type": "array", "items": _output_schema}
registry.register(ToolDefinition("get_analysis_run", "Return the status and frozen cohort for an analysis run.", _analysis_schema, _output_schema, ("organization_member",), "analysis_database", 0, "analysis update time", _analysis_run))
registry.register(ToolDefinition("get_comparable_items", "Return stored product matches for an analysis run.", _analysis_schema, _analysis_array_schema, ("organization_member",), "analysis_database", 0, "analysis update time", _analysis_items))
registry.register(ToolDefinition("get_price_benchmarks", "Return deterministic menu price metrics for an analysis run.", _analysis_schema, _analysis_array_schema, ("organization_member",), "analysis_database", 0, "analysis update time", _analysis_benchmarks))
registry.register(ToolDefinition("get_review_metrics", "Return review metrics and permitted topic classifications for an analysis run.", _analysis_schema, _output_schema, ("organization_member",), "analysis_database", 0, "analysis update time", _analysis_reviews))
registry.register(ToolDefinition("get_demand_signals", "Return explicit demand signals and observed supply status.", _analysis_schema, _analysis_array_schema, ("organization_member",), "analysis_database", 0, "analysis update time", _analysis_demand))
registry.register(ToolDefinition("get_operational_gaps", "Return observed operations metrics for an analysis run.", _analysis_schema, _analysis_array_schema, ("organization_member",), "analysis_database", 0, "analysis update time", _analysis_operations))
registry.register(ToolDefinition("get_findings", "Return validated or draft findings for an analysis run.", _analysis_schema, _analysis_array_schema, ("organization_member",), "analysis_database", 0, "analysis update time", _analysis_findings))
registry.register(ToolDefinition("get_recommendations", "Return evidence-linked recommendations for an analysis run.", _analysis_schema, _analysis_array_schema, ("organization_member",), "analysis_database", 0, "analysis update time", _analysis_recommendations))
registry.register(ToolDefinition("get_analysis_coverage", "Return stage and frozen-input coverage for an analysis run.", _analysis_schema, _output_schema, ("organization_member",), "analysis_database", 0, "analysis update time", _analysis_coverage))
