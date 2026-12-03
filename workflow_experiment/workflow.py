from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from math import asin, cos, radians, sin, sqrt
import re
import time
from uuid import uuid4

from .contracts import Evidence, IntelligenceBundle, Snapshot, StageStatus
from .marketing_operations import analyze_business, build_business_intelligence
from .regional_research import research_market
from .menu_analysis import analyze_menus
from .menu_trial import (
    EXTRACTION_VERSION, MENU_RESEARCH_VERSION, MenuTrial, checkpoint_path, find_saved_menu,
    menu_host, read_checkpoint, write_checkpoint,
)
from .providers import ProviderError, summarize_provider_requests
from .website_analysis import WEBSITE_CATEGORIES, analyze_website

@dataclass(frozen=True)
class StageSpec:
    number: int
    label: str
    runner: str
    progress_message: str
    cache_policy: str
    failure_policy: str = "stop"
    rerunnable: bool = False


@dataclass
class StageResult:
    """Normalized internal result for every workflow stage."""

    status: StageStatus
    detail: str = ""
    data: object | None = None
    gaps: list[str] = field(default_factory=list)
    provider_requests: list[dict] = field(default_factory=list)
    retryable: bool = False

    @classmethod
    def from_raw(cls, value):
        if isinstance(value, cls):
            return value
        if isinstance(value, IntelligenceBundle):
            return cls("completed", "Bundle schema and evidence links validated.", data=value)
        if isinstance(value, tuple) and len(value) == 2:
            status, detail = value
            return cls(status=status, detail=str(detail))
        raise TypeError(f"Stage returned an unsupported result: {type(value).__name__}")


STAGE_SPECS = (
    StageSpec(1, "Validate Place ID", "select", "Finding the selected restaurant...", "places-details"),
    StageSpec(2, "Get restaurant details", "subject_details", "Loading the restaurant's Google profile...", "snapshot"),
    StageSpec(3, "Collect subject reviews", "prepare_subject_context", "Checking recent customer feedback...", "reviews"),
    StageSpec(4, "Analyze subject website", "research_website", "Reading the restaurant's official website...", "website"),
    StageSpec(5, "Describe the restaurant", "describe", "Summarizing what makes this restaurant distinct...", "derived"),
    StageSpec(6, "Find competitor candidates", "discover", "Searching nearby businesses across the restaurant's real occasions...", "candidates"),
    StageSpec(7, "Rank competitors", "qualify", "Comparing candidates to find the strongest competitors...", "ranking"),
    StageSpec(8, "Get competitor details", "details", "Confirming competitor details...", "places-details"),
    StageSpec(9, "Analyze competitor websites", "prepare_competitor_enrichment", "Researching competitor websites...", "website"),
    StageSpec(10, "Collect competitor reviews", "apply_pending_competitor_reviews", "Collecting recent competitor reviews...", "reviews"),
    StageSpec(11, "Analyze menus", "analyze_menu_stage", "Comparing the saved menus across the local market...", "menus", rerunnable=True),
    StageSpec(12, "Build business intelligence", "marketing", "Comparing revenue channels, marketing activity, and operations...", "marketing", rerunnable=True),
    StageSpec(13, "Regional culinary intelligence", "region", "Researching the regional culinary ecosystem...", "market", rerunnable=True),
    StageSpec(14, "Consolidate and verify evidence", "link_evidence", "Consolidating and verifying source evidence...", "evidence"),
    StageSpec(15, "Validate and publish", "publish", "Validating the final intelligence bundle...", "bundle"),
)
STAGES = tuple(spec.label for spec in STAGE_SPECS)
STAGE_BY_NUMBER = {spec.number: spec for spec in STAGE_SPECS}
MENU_MAX_WORKERS = 4
STAGE_PROGRESS_MESSAGES = {spec.number: spec.progress_message for spec in STAGE_SPECS}
GENERIC_TYPES = {"restaurant", "food", "point_of_interest", "establishment"}


def distance_m(first, second):
    lat1, lat2 = radians(first.lat), radians(second.lat)
    delta_lng = radians(second.lng - first.lng)
    arc = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin(delta_lng / 2) ** 2
    return round(12_742_000 * asin(sqrt(min(1.0, arc))))


def competitor_tier(subject, candidate, reason=""):
    """Classify a selected business without pretending every competitor is equal."""
    subject_types = set(subject.types) - GENERIC_TYPES
    candidate_types = set(candidate.types) - GENERIC_TYPES
    shared_types = subject_types & candidate_types
    reason_text = str(reason).casefold()
    occasion_terms = (
        "breakfast", "brunch", "lunch", "dinner", "cocktail", "beer",
        "group", "celebration", "family", "late-night", "late night",
        "craft", "pizza", "taco", "sushi",
    )
    if shared_types and ("restaurant" in candidate.types or "bar" in candidate.types):
        return "direct_competitor"
    if any(term in reason_text for term in occasion_terms):
        return "occasion_competitor"
    if distance_m(subject, candidate) <= 8000:
        return "occasion_competitor"
    return "adjacent_competitor"


class Workflow:
    def __init__(self, manifest, providers, saved_menu=None, cache_dir=None):
        self.manifest = manifest
        self.request = manifest.request
        self.providers = providers
        self.saved_menu = saved_menu
        self.cache_dir = cache_dir
        self.website_analysis = None
        self.subject = None
        self.competitors = []
        self.evidence = {}
        self.candidates = []
        self.qualified = []
        self.decisions = []
        self.market = None
        self.marketing_results = []
        self.marketing_intelligence = None
        self.menu_analysis = None
        self.evidence_validation = None
        self.pending_website = None
        self.pending_website_error = None
        self.pending_identity_error = None
        self.pending_competitor_reviews = None

    @classmethod
    def from_bundle(cls, manifest, providers, bundle, saved_menu=None, cache_dir=None):
        """Rehydrate the local workflow state needed to rerun a later stage."""
        workflow = cls(manifest, providers, saved_menu, cache_dir)
        workflow.subject = bundle.subject.model_copy(deep=True)
        workflow.competitors = [item.model_copy(deep=True) for item in bundle.competitors]
        workflow.candidates = [item.model_copy(deep=True) for item in bundle.candidate_pool]
        workflow.qualified = [candidate for candidate in workflow.candidates
                              if any(decision.get("place_id") == candidate.restaurant_id
                                     and decision.get("included")
                                     for decision in bundle.candidate_decisions)]
        workflow.candidate_queries = (workflow.subject.dna or {}).get("candidate_queries", [])
        workflow.decisions = [dict(item) for item in bundle.candidate_decisions]
        workflow.evidence = {key: value.model_copy(deep=True)
                             for key, value in bundle.evidence_index.items()}
        workflow.marketing_results = []
        workflow.marketing_intelligence = dict(bundle.subject.business_intelligence or {}) or None
        workflow.menu_analysis = dict(bundle.subject.menu_analysis or {}) or None
        workflow.market = dict(bundle.market_context) if bundle.market_context else None
        for snapshot in [workflow.subject, *workflow.competitors]:
            if snapshot.marketing_operations:
                result = dict(snapshot.marketing_operations)
                result.setdefault("place_id", snapshot.identity.restaurant_id)
                result.setdefault("name", snapshot.identity.name)
                workflow.marketing_results.append(result)
        return workflow

    def snapshot(self, identity):
        key = f"identity:{identity.restaurant_id}"
        self.add_evidence(key, identity.restaurant_id, "Google Places",
                          identity.source_url)
        return Snapshot(identity=identity, evidence_ids=[key],
                        sources=[identity.website] if identity.website else [])

    def add_evidence(self, key, place_id, provider, url=None, retrieved_at=None, raw_ref=None):
        self.evidence[key] = Evidence(
            evidence_id=key, restaurant_id=place_id, provider=provider,
            source_url=url, retrieved_at=retrieved_at or datetime.now(UTC),
            raw_ref=raw_ref or key,
        )

    def select(self):
        # Place Details both validates the ID and supplies the subject record.
        # Step 2 then reuses this snapshot instead of making a second call.
        try:
            identity = self.providers.identity(self.request.subject_place_id)
        except ProviderError as error:
            # Preserve the historical stage boundary for diagnostics while
            # avoiding a second Place Details call in Step 2.
            self.pending_identity_error = error
            return "partial", str(error)
        if identity.restaurant_id != self.request.subject_place_id:
            raise ProviderError("Google resolved a different Place ID. Start again with the current ID.")
        if identity.status in {"CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY"}:
            raise ProviderError("The selected restaurant is marked closed.")
        self.subject = self.snapshot(identity)
        return "completed", identity.restaurant_id

    def subject_details(self):
        if self.pending_identity_error is not None:
            raise self.pending_identity_error
        if self.subject is not None:
            return "completed", f"Loaded validated details for {self.subject.identity.name}."
        identity = self.providers.identity(self.request.subject_place_id)
        if identity.restaurant_id != self.request.subject_place_id:
            raise ProviderError("Google resolved a different Place ID. Start again with the current ID.")
        if identity.status in {"CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY"}:
            raise ProviderError("The selected restaurant is marked closed.")
        self.subject = self.snapshot(identity)
        return "completed", identity.name

    def review_result(self, snapshot):
        try:
            data = self.providers.reviews(snapshot.identity.restaurant_id, self.request.requested_at)
            return snapshot, data, None
        except ProviderError as error:
            return snapshot, None, error

    def apply_review_results(self, results, empty_detail):
        if not results:
            return "skipped", empty_detail
        gaps = []
        errors = []
        count = 0
        cached_count = 0
        refreshed_count = 0
        for snapshot, data, error in results:
            if error is not None:
                errors.append(f"{snapshot.identity.name} � {error}")
                continue
            place_id = snapshot.identity.restaurant_id
            key = f"reviews:{place_id}"
            self.add_evidence(key, place_id, "Outscraper", snapshot.identity.source_url)
            snapshot.evidence_ids.append(key)
            snapshot.reviews = {**data, "evidence_id": key}
            count += data["sample_count"]
            cached_count += int(data.get("cache_status") == "reused")
            refreshed_count += int(data.get("cache_status") == "refreshed")
            if data["coverage"] == "bounded sample":
                gaps.append(f"{snapshot.identity.name} reached the five-review test limit or had unusable review records.")
        detail = (f"{count} reviews returned across {len(results)} restaurants "
                  f"({cached_count} cached, {refreshed_count} refreshed).")
        if errors:
            return "failed", " ".join([detail, *errors, *gaps])
        return ("partial", " ".join([detail, *gaps])) if gaps else ("completed", detail)

    def collect_reviews(self, snapshots, empty_detail):
        if not snapshots:
            return "skipped", empty_detail
        with ThreadPoolExecutor(max_workers=min(8, len(snapshots))) as executor:
            results = list(executor.map(self.review_result, snapshots))
        return self.apply_review_results(results, empty_detail)

    def prepare_subject_context(self):
        if self.subject is None:
            return "skipped", "Subject identity is required."
        with ThreadPoolExecutor(max_workers=2) as executor:
            review_future = executor.submit(self.review_result, self.subject)
            website_future = executor.submit(
                analyze_website, self.subject.identity, self.providers, self.cache_dir,
            )
            review_result = review_future.result()
            try:
                self.pending_website = website_future.result()
                self.pending_website_error = None
            except ProviderError as error:
                self.pending_website = None
                self.pending_website_error = error
        return self.apply_review_results([review_result], "No subject reviews returned.")

    def research_website(self):
        identity = self.subject.identity
        if self.pending_website_error is not None:
            raise self.pending_website_error
        if self.pending_website is None:
            analysis, reused = analyze_website(identity, self.providers, self.cache_dir)
        else:
            analysis, reused = self.pending_website
        self.website_analysis = analysis
        observations, categories = self.attach_website_analysis(self.subject, analysis)
        if identity.website is None:
            if analysis.menu_urls:
                return "partial", f"Found {len(analysis.menu_urls)} menu URL(s), but no official website was confirmed."
            return "partial", "No official restaurant website or menu URL was found."
        status = "completed" if len(categories) == len(WEBSITE_CATEGORIES) else "partial"
        action = "Loaded saved website analysis" if reused else "Analyzed the official website"
        return status, f"{action}. {observations} cited findings across {len(categories)} of 4 areas."

    def attach_website_analysis(self, snapshot, analysis):
        evidence_by_url = {}
        observations = []
        for finding in analysis.findings:
            url = finding.source_url
            if url not in evidence_by_url:
                key = f"website:{snapshot.identity.restaurant_id}:{len(evidence_by_url) + 1}"
                self.add_evidence(key, snapshot.identity.restaurant_id, "Official website", url,
                                  analysis.researched_at)
                evidence_by_url[url] = key
                snapshot.evidence_ids.append(key)
            observations.append({**finding.model_dump(), "evidence_id": evidence_by_url[url]})
        snapshot.observations = observations
        for url in (str(value) for value in analysis.menu_urls):
            if url in evidence_by_url:
                continue
            key = f"website:{snapshot.identity.restaurant_id}:{len(evidence_by_url) + 1}"
            self.add_evidence(key, snapshot.identity.restaurant_id, "Website search", url,
                              analysis.researched_at)
            evidence_by_url[url] = key
            snapshot.evidence_ids.append(key)
        urls = list(dict.fromkeys([*(snapshot.sources or []),
                                   *([snapshot.identity.website] if snapshot.identity.website else []),
                                   *(self.evidence[key].source_url for key in evidence_by_url.values())]))
        snapshot.sources = urls
        return len(observations), {finding.category for finding in analysis.findings}

    @staticmethod
    def valid_competitor_query(query):
        if not isinstance(query, str):
            return False
        value = query.strip()
        lowered = value.casefold()
        if not 2 <= len(value) <= 80 or "://" in value or "/" in value or ".com" in lowered:
            return False
        if lowered in {"home", "about", "contact", "menu", "breakfast menu", "lunch dinner menu"}:
            return False
        return not lowered.startswith(("home -", "about -", "menu -", "contact -"))

    def describe(self):
        specific_types = [kind for kind in self.subject.identity.types if kind not in GENERIC_TYPES]
        fallback = specific_types[0].replace("_", " ") if specific_types else "restaurants"
        raw_queries = self.website_analysis.search_queries if self.website_analysis else []
        queries = list(dict.fromkeys(query.strip() for query in raw_queries
                                    if self.valid_competitor_query(query)))
        self.search_queries = queries
        self.query = queries[0] if queries else fallback
        places_context = self.providers.place_context.get(self.subject.identity.restaurant_id, {})
        self.subject.dna = {
            "places_types": specific_types, "search_category": self.query,
            "price_level": self.subject.identity.price_level,
            "places_description": places_context.get("description"),
            "hours": places_context.get("hours"),
            "services": places_context.get("service"),
            "search_queries": queries or [fallback],
            "evidence_ids": [self.subject.evidence_ids[0], *dict.fromkeys(
                finding["evidence_id"] for finding in self.subject.observations or []
            )],
        }
        if self.website_analysis is not None:
            observations = self.subject.observations or []
            categories = {finding["category"] for finding in observations}
            self.subject.dna["website_coverage"] = {
                category: "found" if category in categories else "not found in researched pages"
                for category in WEBSITE_CATEGORIES
            }
            self.subject.dna["services_not_found_on_researched_pages"] = self.website_analysis.services_not_found
            self.subject.dna["menu_urls"] = [str(url) for url in self.website_analysis.menu_urls]
            if observations:
                return "completed", f"Website-informed profile: {self.query}."
            if self.subject.identity.types:
                return "completed", f"Places-based profile: {self.query}. Website search context was limited."
            if observations:
                return ("completed" if queries else "partial"), f"Website-informed profile · {self.query}."
        return "partial", f"Places category · {self.query}. No cited website findings available."

    def candidate_result(self, query):
        try:
            found, has_more = self.providers.candidates(self.subject.identity, query)
            return query, found, has_more, None
        except ProviderError as error:
            return query, [], False, error

    def discover(self):
        places_context = self.providers.place_context.get(self.subject.identity.restaurant_id, {})
        location_data = places_context.get("location") or {}
        location = ", ".join(part for part in (
            location_data.get("city"), location_data.get("state"), location_data.get("country"),
        ) if part)
        grounding_text = " ".join([
            self.subject.identity.name,
            " ".join(self.subject.identity.types),
            places_context.get("description") or "",
            " ".join(places_context.get("review_excerpts") or []),
            " ".join(str(value) for value in (places_context.get("service") or {}).values()),
            *(f["finding"] + " " + f["excerpt"] for f in self.subject.observations or []),
        ]).casefold()
        specific_types = []
        for kind in self.subject.identity.types:
            phrase = kind.replace("_", " ")
            if kind not in GENERIC_TYPES and phrase not in specific_types:
                specific_types.append(phrase)
        queries = []

        def add_query(phrase, require_grounding=False):
            if not self.valid_competitor_query(phrase):
                return
            value = phrase.strip()
            if require_grounding:
                stopwords = {"with", "from", "this", "that", "home", "menu", "restaurant", "site", "page"}
                tokens = set(re.findall(r"[a-z]{4,}", value.casefold())) - stopwords
                if not tokens or not any(token in grounding_text for token in tokens):
                    return
            if location and location.casefold() not in value.casefold():
                value = f"{value} in {location}"
            if value not in queries:
                queries.append(value)

        for suggested in self.website_analysis.search_queries if self.website_analysis else []:
            add_query(suggested, require_grounding=True)
        for phrase in specific_types:
            add_query(phrase)

        # These are customer-visit intents, not arbitrary keyword variations.
        # Only add them when the Places profile, reviews, or cited website
        # actually supports the occasion or offering.
        grounded_intents = (
            ("bar and grill", ("bar", "grill")),
            ("breakfast restaurant", ("breakfast",)),
            ("pub", ("pub", "tavern", "beer", "craft beer")),
            ("burger restaurant", ("burger",)),
            ("cocktail bar", ("cocktail",)),
            ("barbecue restaurant", ("smoked", "brisket", "barbecue", "bbq")),
            ("sandwich restaurant", ("sandwich",)),
            ("coffee shop", ("coffee", "java", "espresso")),
        )
        for phrase, signals in grounded_intents:
            if any(signal in grounding_text for signal in signals):
                add_query(phrase)

        # Keep the query set useful even when a small Places profile has very
        # little text. These are category-neighbor searches for the subject's
        # own type, not a fixed list of unrelated businesses.
        fallback_groups = {
            "bar": ("bar and grill", "pub", "tavern", "cocktail bar", "sports bar", "restaurant"),
            "brewpub": ("brewery", "pub", "beer bar", "gastropub", "bar and grill", "restaurant"),
            "cafe": ("coffee shop", "breakfast restaurant", "brunch restaurant", "bakery", "lunch cafe", "restaurant"),
            "restaurant": ("breakfast restaurant", "lunch restaurant", "dinner restaurant", "casual dining", "family restaurant"),
        }
        group = next((fallback_groups[kind] for kind in self.subject.identity.types if kind in fallback_groups),
                     fallback_groups["restaurant"])
        for phrase in group:
            if len(queries) >= 8:
                break
            add_query(phrase)
        if not queries:
            add_query("restaurant")
        queries = queries[:8]
        candidates = {}
        limited = False
        used_queries = []
        gaps = []
        cache_hits_before = self.providers.candidate_cache_hits
        cache_misses_before = self.providers.candidate_cache_misses
        with ThreadPoolExecutor(max_workers=min(8, len(queries))) as executor:
            results = list(executor.map(self.candidate_result, queries))
        for query, found, has_more, error in results:
            used_queries.append(query)
            if error is not None:
                gaps.append(f"{query} � {error}")
                continue
            limited = limited or has_more
            for candidate in found:
                candidates[candidate.restaurant_id] = candidate
        self.candidates = list(candidates.values())[:self.providers.candidate_page_size]
        self.candidate_queries = used_queries
        if self.subject.dna is not None:
            self.subject.dna["candidate_queries"] = used_queries
        detail = (f"{len(self.candidates)} unique candidates from {len(used_queries)} searches within an 8 km "
                  f"geographic radius. Queries: {' · '.join(used_queries)}.")
        cache_hits = self.providers.candidate_cache_hits - cache_hits_before
        cache_misses = self.providers.candidate_cache_misses - cache_misses_before
        if cache_hits or cache_misses:
            detail += f" Candidate searches: {cache_hits} cached, {cache_misses} refreshed."
        if limited:
            detail += " Search limited to one page per phrase."
        if gaps:
            detail += " " + " ".join(gaps)
        if gaps:
            return "failed", detail
        return ("partial", detail) if limited else ("completed", detail)

    def ranking_profile(self, identity):
        profile = {
            "place_id": identity.restaurant_id,
            "name": identity.name,
            "address": identity.address,
            "distance_m": distance_m(self.subject.identity, identity),
            "types": identity.types,
            "price_level": identity.price_level,
            **self.providers.place_context.get(identity.restaurant_id, {}),
        }
        if identity.restaurant_id == self.subject.identity.restaurant_id and self.subject.observations:
            profile["website_findings"] = [
                {"finding": entry["finding"], "kind": entry["kind"]} for entry in self.subject.observations
            ]
        return profile

    def qualify(self):
        subject = self.subject.identity
        eligible = {}
        for candidate in self.candidates:
            if candidate.restaurant_id == subject.restaurant_id:
                reason = "Subject restaurant"
            elif candidate.status in {"CLOSED_TEMPORARILY", "CLOSED_PERMANENTLY"}:
                reason = "Marked closed"
            else:
                eligible[candidate.restaurant_id] = candidate
                reason = "Ranking unavailable"
            self.decisions.append({
                "place_id": candidate.restaurant_id, "name": candidate.name,
                "distance_m": distance_m(subject, candidate), "included": False, "reason": reason,
            })
        if not eligible:
            return "skipped", "No eligible competitor candidates found."
        ranking = self.providers.rank_competitors(
            self.ranking_profile(subject),
            [self.ranking_profile(candidate) for candidate in eligible.values()],
            self.request.competitor_target,
        )
        self.qualified = [eligible[item.place_id] for item in ranking]
        selections = {item.place_id: item.reason for item in ranking}
        for decision in self.decisions:
            place_id = decision["place_id"]
            if place_id in eligible:
                decision["included"] = place_id in selections
                decision["reason"] = selections.get(place_id, "Not selected by the model")
                decision["competitor_tier"] = competitor_tier(
                    subject, eligible[place_id], decision["reason"]
                )
        cache_note = " Loaded saved ranking." if self.providers.ranking_cache_status == "reused" else ""
        return "completed", f"{len(ranking)} selected from {len(eligible)} eligible candidates.{cache_note}"

    def details(self):
        if not self.qualified:
            return "skipped", "No ranked competitors to verify."
        tier_by_id = {
            decision["place_id"]: decision.get("competitor_tier")
            for decision in self.decisions if decision.get("included")
        }
        self.competitors = []
        for identity in self.qualified:
            snapshot = self.snapshot(identity)
            snapshot.dna = {
                "competitor_tier": tier_by_id.get(identity.restaurant_id, "direct_competitor"),
                "tier_basis": "shared Google Places category, stated occasion overlap, and distance",
            }
            self.competitors.append(snapshot)
        return "completed", f"{len(self.competitors)} competitor identities confirmed from Google Places."

    def competitor_website_result(self, competitor):
        try:
            analysis, reused = analyze_website(
                competitor.identity, self.providers, self.cache_dir,
                operation="Analyze competitor website",
            )
            if competitor.identity.website is None and not analysis.findings and not analysis.menu_urls:
                return competitor, None, ProviderError("No official restaurant website or menu URL was found.")
            return competitor, (analysis, reused), None
        except ProviderError as error:
            return competitor, None, error

    def prepare_competitor_enrichment(self):
        if not self.competitors:
            return "skipped", "No verified competitors to research."
        worker_count = min(8, len(self.competitors))
        with ThreadPoolExecutor(max_workers=worker_count) as website_executor, \
                ThreadPoolExecutor(max_workers=worker_count) as review_executor:
            website_futures = [website_executor.submit(self.competitor_website_result, competitor)
                               for competitor in self.competitors]
            review_futures = [review_executor.submit(self.review_result, competitor)
                              for competitor in self.competitors]
            website_results = [future.result() for future in website_futures]
            self.pending_competitor_reviews = [future.result() for future in review_futures]
        analyzed = 0
        reused = 0
        findings = 0
        gaps = []
        for competitor, analysis_result, error in website_results:
            if error is not None:
                gaps.append(f"{competitor.identity.name} � {error}")
                continue
            analysis, was_reused = analysis_result
            count, _ = self.attach_website_analysis(competitor, analysis)
            analyzed += 1
            reused += int(was_reused)
            findings += count
        detail = (f"Loaded {reused} cached and analyzed {analyzed - reused} of {len(self.competitors)} "
                  f"competitor websites with {findings} cited findings.")
        return ("partial", " ".join([detail, *gaps])) if gaps else ("completed", detail)

    def apply_pending_competitor_reviews(self):
        if self.pending_competitor_reviews is None:
            return self.collect_reviews(self.competitors, "No verified competitors to review.")
        return self.apply_review_results(self.pending_competitor_reviews, "No verified competitors to review.")

    def stage_output(self, number, bundle=None):
        if number == 1:
            return {"place_id": self.request.subject_place_id}
        if number == 2:
            return self.subject.identity.model_dump(mode="json") if self.subject else None
        if number == 3:
            return self.subject.reviews if self.subject else None
        if number == 4:
            return {
                "website": str(self.subject.identity.website) if self.subject and self.subject.identity.website else None,
                "menu_urls": [str(url) for url in self.website_analysis.menu_urls]
                if self.website_analysis else [],
                "findings": self.subject.observations or [],
            } if self.subject else None
        if number == 5:
            return {"profile": self.subject.dna} if self.subject else None
        if number == 6:
            return {
                "queries": getattr(self, "candidate_queries", []),
                "candidates": [candidate.model_dump(mode="json") for candidate in self.candidates],
            }
        if number == 7:
            return {"candidate_decisions": self.decisions}
        if number == 8:
            return {"competitors": [{"identity": competitor.identity.model_dump(mode="json"),
                                     "tier": (competitor.dna or {}).get("competitor_tier")}
                                    for competitor in self.competitors]}
        if number == 9:
            return {"competitors": [
                {"name": competitor.identity.name,
                 "website": str(competitor.identity.website) if competitor.identity.website else None,
                 "findings": competitor.observations or []}
                for competitor in self.competitors
            ]}
        if number == 10:
            return {"reviews": [
                {"name": competitor.identity.name, "reviews": competitor.reviews}
                for competitor in self.competitors
            ]}
        if number == 11:
            return self.menu_analysis or {"menus": self.subject.menus if self.subject else None}
        if number == 12:
            return self.marketing_intelligence or {"businesses": self.marketing_results}
        if number == 13:
            return self.market or {"status": "pending", "detail": "Local market research is pending."}
        if number == 14:
            return self.evidence_validation or {"evidence_count": len(self.evidence), "evidence_ids": list(self.evidence)}
        if number == 15 and bundle is not None:
            return {"bundle_id": str(bundle.bundle_id), "run_id": str(bundle.run_id)}
        return None

    def menus(self):
        menu = self.saved_menu
        if menu is None:
            return "skipped", "No saved extracted menu was found for this restaurant. Run Step 9 research and Step 10 extraction first."
        evidence_ids = []
        for index, url in enumerate(menu.sources, 1):
            key = f"menu:{menu.menu_id}:{index}"
            self.add_evidence(key, menu.place_id, "Official menu", url, menu.researched_at)
            evidence_ids.append(key)
        self.subject.evidence_ids.extend(evidence_ids)
        self.subject.sources = list(dict.fromkeys([*(self.subject.sources or []), *menu.sources]))
        self.subject.menus = [{**menu.model_dump(mode="json"), "evidence_ids": evidence_ids}]
        count = len(menu.items)
        return ("completed" if count else "partial"), f"Loaded saved menu · {count}-item sample."

    def analyze_menu_stage(self):
        menu = self.saved_menu
        if menu is not None and menu.extraction_version != EXTRACTION_VERSION:
            menu = self.refresh_subject_menu(menu)
            self.saved_menu = menu
        if menu is not None:
            self.attach_saved_menu(self.subject, menu)
        elif not (self.subject and self.subject.menus):
            return "skipped", "No saved extracted menu was found for this restaurant. Run Step 9 research and Step 10 extraction first."
        results = []
        if self.competitors:
            # Menu extraction is the heaviest LLM fan-out. Keep it parallel,
            # but avoid sending eight large structured-output requests at once.
            with ThreadPoolExecutor(max_workers=min(MENU_MAX_WORKERS, len(self.competitors))) as executor:
                results = list(executor.map(self.collect_competitor_menu, self.competitors))
        gaps = []
        retryable_errors = False
        reused = 0
        refreshed = 0
        snapshot_cached = 0
        missing = 0
        for competitor, saved, cache_status, error in results:
            if error is not None:
                gaps.append(f"{competitor.identity.name}: {error}")
                retryable_errors = retryable_errors or getattr(error, "retryable", False)
                continue
            if saved is None:
                if competitor.menus:
                    snapshot_cached += 1
                elif competitor.identity.website is not None:
                    missing += 1
                continue
            self.attach_saved_menu(competitor, saved)
            reused += int(cache_status == "reused")
            refreshed += int(cache_status == "refreshed")
        self.menu_analysis = analyze_menus(
            self.subject,
            self.competitors,
            providers=self.providers,
            cache_dir=self.cache_dir,
        )
        # Menu analysis is part of the published intelligence bundle, not
        # only a transient stage result. Keep it on the subject snapshot so
        # downstream phases and saved-run reruns can reuse it.
        self.subject.menu_analysis = self.menu_analysis
        count = len(menu.items) if menu is not None else len(self.subject.menus[0].get("items", []))
        businesses = self.menu_analysis["scope"]["businesses_with_saved_menus"]
        if businesses == 1:
            detail = f"Loaded saved menu \u00b7 {count}-item sample."
        else:
            detail = f"Analyzed {count}-item subject menu across {businesses} saved menu businesses."
        attempted = sum(cache_status not in {"missing", "failed"} for _, _, cache_status, _ in results)
        total_cached = reused + snapshot_cached
        if attempted or missing:
            detail += (f" Competitor menus: {total_cached} cached ({snapshot_cached} from saved run, "
                       f"{reused} from menu cache), {refreshed} newly saved, {missing} unavailable.")
        if gaps:
            detail += " " + " ".join(gaps[:3])
        if gaps or (attempted and businesses == 1):
            return StageResult("partial", detail, retryable=retryable_errors)
        return ("completed" if count else "partial"), detail

    def refresh_subject_menu(self, menu):
        """Replace a test-era extraction with a full current extraction."""
        if self.cache_dir is None:
            return menu
        checkpoint = read_checkpoint(checkpoint_path(self.cache_dir, menu.place_id))
        if checkpoint is None:
            return menu
        website = self.subject.identity.website or checkpoint.website
        same_site = menu_host(checkpoint.website) == menu_host(website)
        if checkpoint.version != MENU_RESEARCH_VERSION or not same_site:
            checkpoint = MenuTrial(self.providers).research(
                menu.place_id, website, checkpoint.sources if same_site else (),
            )
            write_checkpoint(checkpoint_path(self.cache_dir, menu.place_id), checkpoint)
        refreshed, _ = MenuTrial(self.providers).extract_or_reuse(
            self.cache_dir, checkpoint, "", "openai", background=True,
        )
        return refreshed

    def attach_saved_menu(self, snapshot, menu):
        evidence_ids = []
        for index, url in enumerate(menu.sources, 1):
            key = f"menu:{menu.menu_id}:{index}"
            self.add_evidence(key, menu.place_id, "Official menu", url, menu.researched_at)
            evidence_ids.append(key)
        snapshot.evidence_ids.extend(key for key in evidence_ids if key not in snapshot.evidence_ids)
        snapshot.sources = list(dict.fromkeys([*(snapshot.sources or []), *menu.sources]))
        snapshot.menus = [{**menu.model_dump(mode="json"), "evidence_ids": evidence_ids}]

    def _collect_competitor_menu_once(self, competitor, provider="openai"):
        current_snapshot_menu = all(
            isinstance(menu, dict) and menu.get("extraction_version") == EXTRACTION_VERSION
            for menu in (competitor.menus or [])
        )
        if competitor.menus and current_snapshot_menu:
            return competitor, None, "snapshot", None
        if self.cache_dir is None or competitor.identity.website is None:
            return competitor, None, "missing", None
        try:
            saved = find_saved_menu(self.cache_dir, competitor.identity.restaurant_id)
            website = competitor.identity.website
            if (saved is not None and saved.extraction_version == EXTRACTION_VERSION
                    and menu_host(saved.website) == menu_host(website)):
                return competitor, saved, "reused", None
            checkpoint = read_checkpoint(checkpoint_path(self.cache_dir, competitor.identity.restaurant_id))
            same_site = checkpoint is not None and menu_host(checkpoint.website) == menu_host(website)
            current_checkpoint = checkpoint is not None and checkpoint.version == MENU_RESEARCH_VERSION
            if checkpoint is None or not same_site or not current_checkpoint:
                known_sources = (self.website_menu_urls(competitor) if same_site else ())
                checkpoint = MenuTrial(self.providers).research(
                    competitor.identity.restaurant_id, website, known_sources,
                )
                if same_site and current_checkpoint:
                    checkpoint = checkpoint.merge(saved)
                write_checkpoint(checkpoint_path(self.cache_dir, competitor.identity.restaurant_id), checkpoint)
            menu, was_reused = MenuTrial(self.providers).extract_or_reuse(
                self.cache_dir, checkpoint, "", provider, background=True,
            )
            return competitor, menu, "reused" if was_reused else "refreshed", None
        except (ProviderError, OSError, ValueError):
            raise

    def collect_competitor_menu(self, competitor):
        providers = ["openai"]
        if self.providers.credentials.get("GEMINI_API_KEY"):
            providers.append("gemini")
        last_error = None
        for provider in providers:
            for attempt in range(2):
                try:
                    return self._collect_competitor_menu_once(competitor, provider)
                except (ProviderError, OSError, ValueError) as error:
                    last_error = error
                    if not getattr(error, "retryable", False) or attempt == 1:
                        break
                    time.sleep(0.25 * (attempt + 1))
            if provider == "openai" and not getattr(last_error, "retryable", False):
                break
        return competitor, None, "failed", last_error

    def website_menu_urls(self, competitor):
        return tuple(
            finding.get("source_url") for finding in (competitor.observations or [])
            if finding.get("source_url") and "menu" in finding.get("source_url", "").casefold()
        )

    def marketing(self):
        if self.subject is None:
            return "skipped", "Subject identity is required."
        snapshots = [self.subject, *self.competitors]

        def research(snapshot):
            return snapshot, analyze_business(
                snapshot, self.providers, self.cache_dir,
                subject=snapshot is self.subject,
                subject_snapshot=self.subject,
            )

        with ThreadPoolExecutor(max_workers=min(8, len(snapshots))) as executor:
            results = list(executor.map(research, snapshots))
        self.marketing_results = []
        gaps = []
        cached_queries = 0
        total_queries = 0
        for snapshot, result in results:
            evidence_ids = []
            seen_urls = set()
            for index, url in enumerate(result.pop("evidence_urls", []), 1):
                if not url or url in seen_urls:
                    continue
                seen_urls.add(url)
                try:
                    key = f"serp:{snapshot.identity.restaurant_id}:{index}"
                    self.add_evidence(key, snapshot.identity.restaurant_id, "OpenAI web search", url)
                except Exception:
                    continue
                evidence_ids.append(key)
                for item in result.get("search_results", []):
                    if item.get("url") == url:
                        item["evidence_id"] = key
            result["evidence_ids"] = evidence_ids
            evidence_by_url = {}
            for evidence_id in evidence_ids:
                evidence = self.evidence.get(evidence_id)
                if evidence and evidence.source_url:
                    evidence_by_url[str(evidence.source_url).rstrip("/")] = evidence_id
            for signal in result.get("signals", []):
                source_url = str(signal.get("source_url") or "").rstrip("/")
                if source_url and source_url in evidence_by_url:
                    signal["evidence_ids"] = [evidence_by_url[source_url]]
            snapshot.evidence_ids.extend(evidence_ids)
            snapshot.marketing_operations = result
            self.marketing_results.append({
                "place_id": snapshot.identity.restaurant_id,
                "name": snapshot.identity.name,
                "signals": result.get("signals", []),
                "signal_summary": result.get("signal_summary", {}),
                "unverified_claims": result.get("unverified_claims", []),
                "social_profiles": result["social_profiles"],
                "search_available": result["search_available"],
                "search_configured": result["search_configured"],
                "search_results": result.get("search_results", []),
                "confidence": result.get("confidence"),
                "queries": result["queries"],
                "cached_queries": result["cached_queries"],
                "status": result["status"],
                "gaps": result["gaps"],
            })
            gaps.extend(f"{snapshot.identity.name}: {gap}" for gap in result["gaps"])
            cached_queries += result["cached_queries"]
            total_queries += len(result["queries"])
        self.marketing_intelligence = build_business_intelligence(
            self.marketing_results, menu_analysis=self.menu_analysis,
        )
        self.subject.business_intelligence = self.marketing_intelligence
        confirmed = sum(item.get("signal_summary", {}).get("confirmed", 0)
                        for item in self.marketing_results)
        finding_count = len(self.marketing_intelligence.get("strategic_findings", []))
        detail = (f"Compared {len(snapshots)} businesses using {confirmed} confirmed signals. "
                  f"Found {finding_count} evidence-backed strategic findings. "
                  f"{cached_queries} of {total_queries} searches loaded from cache.")
        if gaps:
            detail += " " + " ".join(gaps[:3])
        return ("partial", detail) if gaps else ("completed", detail)

    def region(self):
        if self.subject is None:
            return "skipped", "Subject identity is required."
        result, reused = research_market(
            self.subject.identity,
            self.competitors,
            self.providers,
            self.cache_dir,
            place_context=self.providers.place_context.get(self.subject.identity.restaurant_id),
            observations=self.subject.observations,
            dna=self.subject.dna,
        )
        self.market = result
        source_urls = result.get("cited_source_urls") or []
        evidence_ids = []
        for index, url in enumerate(source_urls, 1):
            key = f"market:{self.subject.identity.restaurant_id}:{index}"
            self.add_evidence(key, self.subject.identity.restaurant_id, "OpenAI web search", url)
            evidence_ids.append(key)
        self.subject.evidence_ids.extend(
            key for key in evidence_ids if key not in self.subject.evidence_ids
        )
        evidence_by_url = {str(self.evidence[key].source_url).rstrip("/"): key
                            for key in evidence_ids if self.evidence[key].source_url}
        for finding in result.get("findings", []):
            finding["evidence_ids"] = [evidence_by_url[str(url).rstrip("/")]
                                        for url in finding.get("source_urls", [])
                                        if str(url).rstrip("/") in evidence_by_url]
        channels = result.get("research_channels") or []
        completed = sum(bool(channel.get("grounding_confirmed")) for channel in channels)
        action = "Loaded saved" if reused else "Completed"
        detail = (f"{action} regional culinary intelligence: {completed}/{len(channels)} research channels grounded, "
                  f"{len(result.get('findings', []))} findings, and {len(source_urls)} cited sources.")
        if result.get("gaps"):
            detail += " " + " ".join(result["gaps"][:2])
        status = "completed" if result.get("grounding_confirmed") and not result.get("gaps") else "partial"
        return status, detail

    def link_evidence(self):
        snapshots = [self.subject, *self.competitors]
        missing = []
        linked = 0
        for snapshot in snapshots:
            if snapshot is None:
                continue
            for evidence_id in snapshot.evidence_ids:
                if evidence_id not in self.evidence:
                    missing.append({"restaurant_id": snapshot.identity.restaurant_id,
                                    "evidence_id": evidence_id})
                else:
                    linked += 1
        self.evidence_validation = {
            "evidence_count": len(self.evidence),
            "linked_claim_records": linked,
            "missing_evidence_links": missing,
            "verified": not missing,
        }
        if missing:
            return "partial", f"Verified {linked} evidence links; {len(missing)} links are missing source records."
        return "completed", f"Verified {linked} evidence links across {len(self.evidence)} source records."

    def progress(self, stage, message, kind="stage_started"):
        self.manifest.progress_message = message
        self.manifest.progress_events.append({
            "event_id": str(uuid4()), "kind": kind, "stage": stage.number,
            "stage_label": stage.label, "message": message,
            "created_at": datetime.now(UTC).isoformat(),
        })

    def checkpoint(self):
        """Return the latest durable state without publishing it to a customer."""
        if self.subject is None:
            return None
        return self.publish()

    def run(self, update):
        self.manifest.status = "running"
        bundle = None
        for stage, spec in zip(self.manifest.stages, STAGE_SPECS, strict=True):
            if stage.status in {"completed", "partial", "skipped"}:
                continue
            step = getattr(self, spec.runner)
            stage.status = "running"
            stage.attempts += 1
            stage.retryable = False
            stage.error_code = None
            stage.next_retry_at = None
            stage.started_at = datetime.now(UTC)
            requests_before = len(self.providers.snapshot_calls())
            self.progress(stage, spec.progress_message)
            update(self.manifest)
            try:
                result = StageResult.from_raw(step())
                if isinstance(result.data, IntelligenceBundle):
                    bundle = result.data
                result.provider_requests = self.providers.snapshot_calls()[requests_before:]
                result.data = self.stage_output(stage.number, bundle)
                stage.status, stage.detail, stage.output = result.status, result.detail, result.data
                stage.gaps = list(result.gaps)
                stage.provider_requests = result.provider_requests
                stage.retryable = result.retryable
            except ProviderError as error:
                stage.status, stage.detail = "failed", str(error)
                stage.output = {"error": str(error)}
                stage.gaps = [str(error)]
                stage.provider_requests = self.providers.snapshot_calls()[requests_before:]
                stage.retryable = error.retryable
                stage.error_code = error.code
            stage.ended_at = datetime.now(UTC)
            self.manifest.provider_requests = self.providers.snapshot_calls()
            self.manifest.cost_summary = summarize_provider_requests(self.manifest.provider_requests)
            if stage.status in {"partial", "failed", "skipped"}:
                self.manifest.warnings.append(f"{stage.label} · {stage.detail}")
            if stage.status == "failed" and spec.failure_policy == "stop":
                self.progress(stage, f"I couldn't complete {stage.label.lower()}.", "stage_failed")
                skip_detail = ("Restaurant identity is required."
                               if stage.number <= 2 else f"Stopped after failure in {stage.label}.")
                for pending in self.manifest.stages[stage.number:]:
                    pending.status, pending.detail = "skipped", skip_detail
                break
            update(self.manifest, None, self.checkpoint())
        self.manifest.ended_at = datetime.now(UTC)
        self.manifest.status = "failed" if bundle is None else ("partial" if self.manifest.warnings else "completed")
        if bundle is not None:
            self.progress(self.manifest.stages[-1], "The restaurant intelligence bundle is ready.", "run_completed")
        else:
            self.progress(self.manifest.stages[-1], "The run stopped before a validated bundle was created.", "run_failed")
        update(self.manifest, bundle)

    def publish(self):
        return IntelligenceBundle(
            bundle_id=uuid4(), run_id=self.request.run_id,
            created_at=datetime.now(UTC), subject=self.subject, competitors=self.competitors,
            candidate_decisions=self.decisions, market_context=self.market, evidence_index=self.evidence,
            coverage={str(stage.number): stage.status for stage in self.manifest.stages[:-1]},
            warnings=self.manifest.warnings,
            candidate_pool=self.candidates,
        )

