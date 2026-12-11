"""In-process tool registry. Keep this interface independent of MCP transport."""
from dataclasses import dataclass
from typing import Callable
from uuid import uuid4
from django.utils import timezone
from apps.context_tools.models import ToolInvocation
from apps.restaurants.models import PlaceSnapshot, Restaurant, Review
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
    from apps.integrations.services.policies import DataPolicyBlocked, require_provider_permission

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
    from apps.integrations.services.policies import DataPolicyBlocked, require_provider_permission

    item = Restaurant.objects.get(pk=inputs["restaurant_id"])
    try:
        require_provider_permission("outscraper", "allow_customer_display")
    except DataPolicyBlocked:
        return []
    return [{"rating": str(review.rating) if review.rating is not None else None, "text": review.text, "published_at": review.published_at.isoformat() if review.published_at else None, "provider": review.provider} for review in item.reviews.filter(content_expires_at__gt=timezone.now()).order_by("-published_at")[:inputs.get("limit", 20)]]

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

def _menus(inputs):
    from apps.documents.models import UploadedDocument
    documents = UploadedDocument.objects.filter(restaurant_id=inputs["restaurant_id"], document_type="menu").order_by("-uploaded_at")[:inputs.get("limit", 10)]
    return [{"name": doc.original_name, "uploaded_at": doc.uploaded_at.isoformat(), "metadata": doc.metadata} for doc in documents]

def _user_information(inputs):
    from apps.documents.models import ExtractedFact
    facts = ExtractedFact.objects.filter(restaurant_id=inputs["restaurant_id"], verified_by_user=True).order_by("-extracted_at")
    return [{"key": fact.key, "value": fact.value, "source_excerpt": fact.source_excerpt} for fact in facts[:inputs.get("limit", 50)]]


_id_schema = {"type": "object", "properties": {"restaurant_id": {"type": "integer"}}, "required": ["restaurant_id"], "additionalProperties": False}
_output_schema = {"type": "object", "additionalProperties": True}
registry.register(ToolDefinition("get_restaurant_profile", "Return normalized restaurant profile fields.", _id_schema, _output_schema, ("organization_member",), "restaurant_database", 0, "live database", _restaurant))
registry.register(ToolDefinition("get_google_places_information", "Return the latest stored Google Places snapshot.", _id_schema, _output_schema, ("organization_member",), "google_places", 0, "snapshot retrieval time", _place))
registry.register(ToolDefinition("get_recent_reviews", "Return stored recent restaurant reviews.", _id_schema, {"type": "array", "items": _output_schema}, ("organization_member",), "review_database", 0, "review retrieval time", _reviews))
registry.register(ToolDefinition("get_uploaded_menus", "Return metadata for uploaded restaurant menus.", _id_schema, {"type": "array", "items": _output_schema}, ("organization_member",), "document_database", 0, "upload time", _menus))
registry.register(ToolDefinition("get_user_provided_information", "Return facts explicitly verified by the user.", _id_schema, {"type": "array", "items": _output_schema}, ("organization_member",), "user_submissions", 0, "verification time", _user_information))
registry.register(ToolDefinition("get_restaurant_menu", "Return menus permitted for customer display.", _id_schema, {"type": "array", "items": _output_schema}, ("organization_member",), "restaurant_intelligence", 0, "menu observation time", _intelligence_menu))
registry.register(ToolDefinition("get_restaurant_evidence", "Return evidence permitted for customer display.", _id_schema, {"type": "array", "items": _output_schema}, ("organization_member",), "restaurant_intelligence", 0, "evidence observation time", _intelligence_evidence))

