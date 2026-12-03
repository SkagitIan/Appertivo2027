from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, HttpUrl, JsonValue, StringConstraints, model_validator

PlaceId = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9_-]{1,255}$")]
MenuId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
StageStatus = Literal["pending", "running", "completed", "partial", "skipped", "failed"]


class StartRun(BaseModel, extra="forbid"):
    place_id: PlaceId
    request_id: UUID | None = None
    menu_id: MenuId | None = None


class RunRequest(BaseModel):
    run_id: UUID
    subject_place_id: PlaceId
    requested_at: datetime
    menu_id: MenuId | None = None
    config_version: str = "experiment-3"
    review_days: int = 90
    competitor_target: int = 12


class Identity(BaseModel):
    restaurant_id: PlaceId
    name: str = Field(min_length=1)
    address: str | None = None
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    status: str | None = None
    types: list[str] = Field(default_factory=list)
    website: HttpUrl | None = None
    source_url: HttpUrl | None = None
    price_level: str | None = None


class Evidence(BaseModel):
    evidence_id: str
    restaurant_id: PlaceId | None
    provider: str
    source_url: HttpUrl | None = None
    retrieved_at: datetime
    raw_ref: str | None = None


class Snapshot(BaseModel):
    identity: Identity
    evidence_ids: list[str]
    dna: dict[str, JsonValue] | None = None
    reviews: dict[str, JsonValue] | None = None
    sources: list[HttpUrl] | None = None
    menus: list[dict[str, JsonValue]] | None = None
    observations: list[dict[str, JsonValue]] | None = None
    marketing_operations: dict[str, JsonValue] | None = None
    business_intelligence: dict[str, JsonValue] | None = None
    menu_analysis: dict[str, JsonValue] | None = None


class Stage(BaseModel):
    number: int
    label: str
    status: StageStatus = "pending"
    attempts: int = 0
    retryable: bool = False
    error_code: str | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    next_retry_at: datetime | None = None
    detail: str = ""
    output: JsonValue | None = None
    gaps: list[str] = Field(default_factory=list)
    provider_requests: list[dict[str, JsonValue]] = Field(default_factory=list)


class RunManifest(BaseModel):
    request: RunRequest
    status: Literal["queued", "running", "completed", "partial", "failed"] = "queued"
    stages: list[Stage]
    ended_at: datetime | None = None
    warnings: list[str] = Field(default_factory=list)
    provider_requests: list[dict[str, JsonValue]] = Field(default_factory=list)
    progress_message: str = ""
    progress_events: list[dict[str, JsonValue]] = Field(default_factory=list)
    cost_summary: dict[str, JsonValue] = Field(default_factory=dict)
    estimated_cost_usd: None = None


class IntelligenceBundle(BaseModel):
    schema_version: Literal["0.1-experiment"] = "0.1-experiment"
    bundle_id: UUID
    run_id: UUID
    created_at: datetime
    subject: Snapshot
    competitors: list[Snapshot]
    candidate_decisions: list[dict[str, JsonValue]]
    market_context: dict[str, JsonValue] | None
    evidence_index: dict[str, Evidence]
    coverage: dict[str, StageStatus]
    warnings: list[str]
    candidate_pool: list[Identity] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_links(self):
        snapshots = [self.subject, *self.competitors]
        ids = {item.identity.restaurant_id for item in snapshots}
        if len(ids) != len(snapshots):
            raise ValueError("Restaurant IDs must be unique.")
        for key, evidence in self.evidence_index.items():
            if key != evidence.evidence_id or evidence.restaurant_id not in ids | {None}:
                raise ValueError("Evidence index contains an invalid key or restaurant.")
        for item in snapshots:
            for key in item.evidence_ids:
                evidence = self.evidence_index.get(key)
                if evidence is None or evidence.restaurant_id != item.identity.restaurant_id:
                    raise ValueError("Identity evidence must belong to the same restaurant.")
        return self

