import unittest

try:  # this experiment's own test stack is not in requirements.txt; skip instead of erroring
    import fastapi  # noqa: F401
    import pytest  # noqa: F401
except ImportError:
    raise unittest.SkipTest("workflow_experiment needs pytest and fastapi, which are not installed")

import json
from datetime import UTC, datetime, timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from .api import create_app
from .contracts import Identity, IntelligenceBundle, Snapshot
from .menu_trial import SavedMenu, saved_menu_path, write_checkpoint
from .marketing_operations import _location, analyze_business, build_business_intelligence
from .menu_analysis import analyze_menus
from .providers import LiveProviders, ProviderError, review_summary
from .workflow import competitor_tier
from .website_analysis import analyze_website


@pytest.fixture
def client():
    with TemporaryDirectory() as cache_dir:
        yield TestClient(create_app({"GOOGLE_PLACES_API_KEY": "mock", "OUTSCRAPER_API_KEY": "mock",
                                     "OPENAI_API_KEY": "mock"}, cache_dir))


def place(place_id, name, latitude):
    return {"id": place_id, "displayName": {"text": name},
            "location": {"latitude": latitude, "longitude": -122.33},
            "businessStatus": "OPERATIONAL", "types": ["brewpub", "restaurant"]}


def provider_response(provider, method, url, headers, operation, **kwargs):
    if operation == "Build business intelligence":
        data = {
            "business": "Test Restaurant",
            "location": "Burlington, Washington, United States",
            "grounding_confirmed": True,
            "searches": [
                {"query_id": "q1", "query": '"Test Restaurant" Burlington, Washington, United States',
                 "query_kind": "branded", "search_completed": True,
                 "results": [{"name": "Test Restaurant", "url": "https://example.com/",
                               "source_domain": "example.com", "source_type": "official_site",
                               "market_role": "subject", "observation": "Official site.",
                               "source_supported": True, "business_match": True}]},
                {"query_id": "q2", "query": "bar in Burlington, Washington, United States",
                 "query_kind": "local_intent", "search_completed": True,
                 "results": []},
                {"query_id": "q3", "query": '"Test Restaurant" restaurant Burlington, Washington, United States',
                 "query_kind": "service_intent", "search_completed": True,
                 "results": []},
            ],
            "social_profiles": [], "offers_promoted": ["Catering"],
            "limitations": [],
        }
        return {"status": "completed", "output": [{"type": "message",
                "content": [{"type": "output_text", "text": json.dumps(data)}]}]}
    if operation.startswith("Regional culinary research:"):
        channel = operation.split(":", 1)[1].strip()
        classification = {
            "culinary_culture": "regional_identity",
            "trend_movement": "emerging",
            "restaurant_activity": "industry_condition",
            "seasonal_opportunities": "seasonal",
        }.get(channel, "established")
        data = {
            "channel": channel,
            "geography": "Burlington, Washington; Skagit Valley, Washington; Puget Sound, Washington",
            "queries": [f"{channel} Burlington Washington"],
            "grounding_confirmed": True,
            "findings": [{
                "title": f"Test {channel}", "claim": "A grounded regional finding.",
                "classification": classification, "geography": "Skagit Valley, Washington",
                "time_period": "2025-2026", "direction": "growing",
                "source_urls": ["https://example.com/regional"], "source_type": "local_news",
                "published_date": "2026-12-01", "evidence": "Test source evidence.",
                "confidence": "moderate",
            }],
            "limitations": ["Test response."],
        }
        return {"status": "completed", "output": [{"type": "message",
                "content": [{"type": "output_text", "text": json.dumps(data)}]}]}
    if operation == "Find restaurant website":
        data = {"website_url": None, "menu_urls": []}
        return {"status": "completed", "output": [{"type": "message",
                "content": [{"type": "output_text", "text": json.dumps(data)}]}]}
    if operation == "Text Search":
        assert kwargs["json"]["pageSize"] == 20
        assert "locationBias" in kwargs["json"]
        assert "locationRestriction" not in kwargs["json"]
        assert "places.reviews" in headers["X-Goog-FieldMask"].split(",")
        return {"places": [place("subject", "Subject Kitchen", 48.4), place("rival", "Rival Kitchen", 48.41)]}
    if operation == "Rank competitors":
        assert kwargs["json"]["max_output_tokens"] == 8000
        candidates = json.loads(kwargs["json"]["input"])["candidates"]
        return model_ranking([candidate["place_id"] for candidate in candidates[:12]])
    if operation == "Place Details":
        key = url.rsplit("/", 1)[-1]
        return place(key, "Subject Kitchen" if key == "subject" else "Rival Kitchen", 48.4 if key == "subject" else 48.41)
    key = kwargs["params"]["query"]
    row = {"reviews_id": "r1", "review_timestamp": kwargs["params"]["start"], "review_rating": 4}
    return {"status": "Success", "data": [{"place_id": key, "reviews_data": [row]}]}


def test_places_address_components_supply_query_location():
    row = {
        "addressComponents": [
            {"longText": "Burlington", "shortText": "Burlington", "types": ["locality"]},
            {"longText": "Washington", "shortText": "WA", "types": ["administrative_area_level_1"]},
            {"longText": "United States", "shortText": "US", "types": ["country"]},
        ]
    }
    from .providers import address_location
    assert address_location(row) == {"city": "Burlington", "state": "WA", "country": "US"}


def test_serp_location_expands_places_short_codes():
    identity = Identity(restaurant_id="subject", name="Train Wreck", address="Burlington, WA",
                        lat=48.47, lng=-122.33)
    assert _location(identity, {"location": {"city": "Burlington", "state": "WA", "country": "US"}}) \
        == "Burlington, Washington, United States"


def test_place_details_are_reused_from_persistent_cache():
    credentials = {"GOOGLE_PLACES_API_KEY": "mock"}
    with TemporaryDirectory() as cache_dir:
        providers = LiveProviders(credentials, cache_dir)
        with patch.object(LiveProviders, "request", side_effect=provider_response) as requests:
            first = providers.identity("subject")
            second = providers.identity("subject")
        assert first == second
        assert requests.call_count == 1
        assert providers.place_cache_hits == 1


def test_menu_analysis_groups_families_and_ignores_extraction_fragments():
    def snapshot(place_id, name, items):
        return Snapshot(
            identity=Identity(restaurant_id=place_id, name=name, lat=48.4, lng=-122.3),
            evidence_ids=[], menus=[{"items": items}],
        )

    source = "https://example.com/menu"
    subject = snapshot("subject", "Subject", [
        {"name": "Train Wreck Burger", "section": "Burgers", "price": None, "source_url": source},
        {"name": "You are pb to my j", "section": "Menu", "price": None, "source_url": source},
    ])
    rival_one = snapshot("rival-one", "Rival One", [
        {"name": "Double Burger", "section": "Burgers", "price": "$14", "source_url": source},
    ])
    rival_two = snapshot("rival-two", "Rival Two", [
        {"name": "Cheeseburger", "section": "Burgers", "price": "$15", "source_url": source},
    ])
    result = analyze_menus(subject, [rival_one, rival_two])
    assert result["scope"]["subject_item_count"] == 1
    burger = next(row for row in result["market_penetration"] if row["canonical_item"] == "burgers")
    assert burger["businesses_offering"] == 3
    assert burger["comparison_basis"] == "menu family"


def test_menu_opportunities_group_related_subject_items_into_a_strength():
    def snapshot(place_id, name, items):
        return Snapshot(
            identity=Identity(restaurant_id=place_id, name=name, lat=48.4, lng=-122.3),
            evidence_ids=[], menus=[{"items": [{"name": item, "section": "APPETIZERS"} for item in items]}],
        )

    subject = snapshot("subject", "Train Wreck", [
        "Dungeness Crab Cakes", "Fried Oysters", "Oyster Shooter", "Skagit Poke",
    ])
    rival = snapshot("rival", "Rival", ["Pretzel & Cheese"])
    result = analyze_menus(subject, [rival])
    strengths = [row for row in result["opportunities"] if row["type"] == "potential_strength"]
    assert len(strengths) == 1
    assert strengths[0]["family"] == "seafood appetizers"
    assert strengths[0]["subject_item_count"] == 4
    assert result["opportunity_summary"]["grouped_strength_count"] == 1


def test_competitors_are_labeled_by_market_role():
    subject = Identity(restaurant_id="subject", name="Subject", lat=48.4, lng=-122.3,
                       types=["bar", "restaurant"])
    direct = Identity(restaurant_id="direct", name="Direct", lat=48.401, lng=-122.3,
                      types=["bar", "restaurant"])
    occasion = Identity(restaurant_id="occasion", name="Occasion", lat=48.401, lng=-122.3,
                        types=["restaurant"])
    adjacent = Identity(restaurant_id="adjacent", name="Adjacent", lat=48.5, lng=-122.3,
                        types=["brewery"])
    assert competitor_tier(subject, direct, "") == "direct_competitor"
    assert competitor_tier(subject, occasion, "Competes for group dinner occasions") == "occasion_competitor"
    assert competitor_tier(subject, adjacent, "") == "adjacent_competitor"


def test_marketing_operations_scores_and_caches_openai_research():
    provider = LiveProviders({"OPENAI_API_KEY": "mock"}, cache_dir=TemporaryDirectory().name)
    provider.place_context["subject"] = {
        "location": {"city": "Burlington", "state": "WA", "country": "US"},
        "hours": ["Open 8am-10pm"],
        "service": {"dineIn": True, "servesCocktails": True},
    }
    snapshot = Snapshot(
        identity=Identity(restaurant_id="subject", name="Train Wreck", address="Burlington, WA",
                          lat=48.47, lng=-122.33, website="https://example.com/"),
        evidence_ids=[], dna={"search_category": "bar", "services": {"dineIn": True}},
        reviews={"sample_count": 5, "average_rating": 4.5},
        observations=[{"finding": "Offers catering", "excerpt": "Order online", "source_url": "https://example.com/"}],
    )
    data = {
        "business": "Train Wreck", "location": "Burlington, Washington, United States",
        "grounding_confirmed": True,
        "searches": [
            {"query_id": "q1", "query": '"Train Wreck" Burlington, Washington, United States',
             "query_kind": "branded", "search_completed": True, "results": [
                {"name": "Train Wreck", "url": "https://example.com/", "source_domain": "example.com",
                 "source_type": "official_site", "market_role": "subject", "observation": "Catering and ordering.",
                 "source_supported": True, "business_match": True},
                {"name": "Train Wreck Instagram", "url": "https://instagram.com/trainwreck",
                 "source_domain": "instagram.com", "source_type": "social", "market_role": "subject",
                 "observation": "Recent post dated today.", "source_supported": True, "business_match": True},
             ]},
            {"query_id": "q2", "query": "bar in Burlington, Washington, United States",
             "query_kind": "local_intent", "search_completed": True, "results": []},
            {"query_id": "q3", "query": '"Train Wreck" catering Burlington, Washington, United States',
             "query_kind": "service_intent", "search_completed": True, "results": []},
        ],
        "social_profiles": [{"platform": "Instagram", "url": "https://instagram.com/trainwreck",
                             "profile_name": "Train Wreck", "linked_from_official_site": True,
                             "recent_activity_observed": True, "source_supported": True}],
        "offers_promoted": ["Catering"], "limitations": [],
    }
    response = {"status": "completed", "output": [{"type": "message",
               "content": [{"type": "output_text", "text": json.dumps(data)}]}]}
    with TemporaryDirectory() as cache_dir, patch.object(provider, "openai_response", return_value=response) as search:
        provider.review_cache_dir = None
        first = analyze_business(snapshot, provider, cache_dir, subject=True)
        second = analyze_business(snapshot, provider, cache_dir, subject=True)
    assert search.call_count == 1
    assert first["signals"]
    assert any(signal["signal"] == "catering" and signal["status"] == "confirmed"
               for signal in first["signals"])
    assert any(signal["signal"] == "online_ordering" and signal["status"] == "confirmed"
               for signal in first["signals"])
    assert first["social_profiles"][0]["platform"] == "Instagram"
    assert second["cached_queries"] == 3


def test_marketing_without_openai_keeps_search_unknown_and_does_not_overstate_operations():
    provider = LiveProviders({})
    provider.place_context["subject"] = {
        "location": {"city": "Burlington", "state": "WA", "country": "US"},
        "hours": ["Open 8am-10pm"],
        "service": {"dineIn": True, "servesLunch": None, "servesCocktails": True},
    }
    snapshot = Snapshot(
        identity=Identity(restaurant_id="subject", name="Train Wreck", address="Burlington, WA",
                          lat=48.47, lng=-122.33),
        evidence_ids=[], dna={"search_category": "bar"},
        reviews={"sample_count": 5, "rated_count": 5, "average_rating": 4.4,
                 "coverage": "bounded sample"},
    )
    with TemporaryDirectory() as cache_dir:
        result = analyze_business(snapshot, provider, cache_dir, subject=True)
    assert result["status"] == "partial"
    assert any(signal["signal"] == "search_presence" and signal["status"] == "unknown"
               for signal in result["signals"])
    assert any(signal["signal"] == "dine_in" and signal["status"] == "confirmed"
               for signal in result["signals"])
    assert any(signal["signal"] == "recent_review_sample" and signal["status"] == "confirmed"
               for signal in result["signals"])
    assert "OPENAI_API_KEY" in result["gaps"][0]


def test_business_intelligence_compares_signals_without_scores():
    subject = {
        "place_id": "subject", "name": "Subject", "signals": [
            {"id": "subject:revenue_channel:retail_food_products", "category": "revenue_channel",
             "signal": "retail_food_products", "status": "confirmed", "evidence_ids": ["e1"]},
            {"id": "subject:revenue_channel:custom_bakery_orders", "category": "revenue_channel",
             "signal": "custom_bakery_orders", "status": "confirmed", "evidence_ids": ["e2"]},
        ], "signal_summary": {"confirmed": 2}, "grounding_confirmed": True,
    }
    competitor = {
        "place_id": "competitor", "name": "Competitor", "signals": [
            {"id": "competitor:revenue_channel:catering", "category": "revenue_channel",
             "signal": "catering", "status": "confirmed", "evidence_ids": ["e3"]},
        ], "signal_summary": {"confirmed": 1}, "grounding_confirmed": True,
    }
    result = build_business_intelligence([subject, competitor])
    assert "marketing_score" not in result["businesses"][0]
    assert any(row["signal"] == "catering" and row["subject_status"] == "unknown"
               for row in result["revenue_channels"])
    assert any(item["finding_type"] == "cross_data_hypothesis" for item in result["strategic_findings"])


def test_places_candidates_apply_hard_eight_kilometer_filter():
    provider = LiveProviders({"GOOGLE_PLACES_API_KEY": "mock"})
    subject = Identity(restaurant_id="subject", name="Subject", address="Burlington, WA",
                       lat=48.475, lng=-122.33)
    inside = place("inside", "Nearby Bar", 48.48)
    outside = place("outside", "Far Bar", 49.0)
    with patch.object(provider, "request", return_value={"places": [inside, outside]}):
        candidates, has_more = provider.candidates(subject, "bar in Burlington, WA")
    assert has_more is False
    assert [candidate.restaurant_id for candidate in candidates] == ["inside"]


def model_ranking(ids):
    text = json.dumps({"competitors": [{"place_id": key, "reason": "Similar visit"} for key in ids]})
    return {"status": "completed", "output": [{"type": "message",
             "content": [{"type": "output_text", "text": text}]}]}


def start(client, **data):
    response = client.post("/runs", json={"place_id": "subject", **data})
    assert response.status_code == 202
    return "/runs/" + response.json()["run_id"]


def test_run_publishes_validated_bundle(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "Run workflow" in page.text
    assert 'id="competitor-names"' in page.text
    assert "Run sample restaurant" not in page.text
    request_id = "be7a89b4-0914-4268-85a3-a65965d583bf"
    with patch.object(LiveProviders, "request", side_effect=provider_response) as provider:
        url = start(client, request_id=request_id)
        assert start(client, request_id=request_id) == url
    assert provider.call_count == 19
    manifest = client.get(url).json()
    assert manifest["status"] == "partial"
    assert len(manifest["stages"]) == 15
    assert manifest["stages"][10]["status"] == "skipped"
    assert manifest["stages"][-1]["status"] == "completed"
    bundle = client.get(url + "/bundle").json()
    assert bundle["subject"]["identity"]["name"] == "Subject Kitchen"
    assert bundle["subject"]["reviews"]["sample_count"] == 1
    assert [entry["identity"]["restaurant_id"] for entry in bundle["competitors"]] == ["rival"]
    assert bundle["subject"]["menus"] is None
    assert bundle["market_context"]["schema_version"] == "regional-culinary-1"
    assert len(bundle["market_context"]["research_channels"]) == 4
    bundle["subject"]["evidence_ids"].append(bundle["competitors"][0]["evidence_ids"][0])
    with pytest.raises(ValidationError):
        IntelligenceBundle.model_validate(bundle)


def test_latest_run_can_rerun_step_twelve_from_saved_bundle(client):
    with patch.object(LiveProviders, "request", side_effect=provider_response):
        url = start(client)
    latest = client.get("/runs/latest")
    assert latest.status_code == 200
    assert latest.json()["request"]["run_id"] in url
    response = client.post(url + "/stages/12/rerun", json={})
    assert response.status_code == 202
    manifest = client.get(url).json()
    stage = manifest["stages"][11]
    assert stage["status"] in {"completed", "partial"}
    assert stage["output"]["businesses"]


def test_latest_run_survives_app_restart():
    credentials = {"GOOGLE_PLACES_API_KEY": "mock", "OUTSCRAPER_API_KEY": "mock",
                   "OPENAI_API_KEY": "mock"}
    with TemporaryDirectory() as cache_dir, patch.object(LiveProviders, "request",
                                                         side_effect=provider_response):
        first_client = TestClient(create_app(credentials, cache_dir))
        start(first_client)
        second_client = TestClient(create_app(credentials, cache_dir))
        latest = second_client.get("/runs/latest")
    assert latest.status_code == 200
    assert latest.json()["status"] in {"completed", "partial"}
    assert second_client.get("/runs/" + latest.json()["request"]["run_id"] + "/bundle").status_code == 200


def test_main_run_loads_latest_or_exact_saved_menu_without_extraction():
    source = "https://example.com/lunch"
    extracted_at = datetime.now(UTC)
    older = SavedMenu(
        menu_id="a" * 64, place_id="subject", research_version="b" * 64,
        researched_at=extracted_at, extracted_at=extracted_at, extraction_version=1,
        provider="openai", model="gpt-5-mini", focus="", website="https://example.com/",
        sources=[source], items=[{"name": "Lunch Burger", "section": "Lunch", "price": "$12", "source_url": source}],
    )
    newer = older.model_copy(update={"menu_id": "c" * 64, "extracted_at": extracted_at + timedelta(seconds=1)})
    credentials = {"GOOGLE_PLACES_API_KEY": "mock", "OUTSCRAPER_API_KEY": "mock", "OPENAI_API_KEY": "mock"}
    with TemporaryDirectory() as cache_dir:
        for menu in (older, newer):
            write_checkpoint(saved_menu_path(cache_dir, menu.place_id, menu.menu_id), menu)
        client = TestClient(create_app(credentials, cache_dir))
        with patch.object(LiveProviders, "request", side_effect=provider_response) as requests:
            wrong_place = client.post("/runs", json={"place_id": "rival", "menu_id": older.menu_id})
            assert wrong_place.status_code == 404
            requests.assert_not_called()
            latest_run = start(client)
            exact_run = start(client, menu_id=older.menu_id)
            # The second run reuses the cached candidate searches.
            assert requests.call_count == 19
        for path, expected in ((latest_run, newer), (exact_run, older)):
            manifest = client.get(path).json()
            assert manifest["request"]["menu_id"] == expected.menu_id
            assert manifest["stages"][10]["status"] == "completed"
            assert manifest["stages"][10]["detail"] == "Loaded saved menu · 1-item sample."
            bundle = client.get(path + "/bundle").json()
            saved = bundle["subject"]["menus"][0]
            assert saved["menu_id"] == expected.menu_id
            assert saved["items"] == [item.model_dump() for item in expected.items]
            assert bundle["subject"]["menu_analysis"]["scope"]["subject_item_count"] == 1
            assert bundle["evidence_index"][saved["evidence_ids"][0]]["source_url"] == source
            assert bundle["competitors"][0]["menus"] is None


def test_failed_identity_blocks_publication(client):
    with patch.object(LiveProviders, "identity", side_effect=ProviderError("Unavailable.")):
        url = start(client)
    manifest = client.get(url).json()
    assert manifest["status"] == "failed"
    assert manifest["stages"][1]["detail"] == "Unavailable."
    assert client.get(url + "/bundle").status_code == 409


def test_any_failed_stage_stops_the_remaining_workflow(client):
    with patch.object(LiveProviders, "request", side_effect=provider_response), \
            patch("workflow_experiment.workflow.analyze_website",
                  side_effect=ProviderError("Website analysis failed.")):
        url = start(client)
    manifest = client.get(url).json()
    assert manifest["status"] == "failed"
    assert manifest["stages"][3]["status"] == "failed"
    assert all(stage["status"] == "skipped" for stage in manifest["stages"][4:])
    assert manifest["stages"][4]["detail"] == "Stopped after failure in Analyze subject website."


def test_website_analysis_uses_unrestricted_menu_fallback():
    official = "https://example.com/"
    menu = "https://order.example-menu.com/train-wreck"
    calls = []

    class Providers:
        credentials = {"OPENAI_API_KEY": "mock"}

        def openai_response(self, operation, headers, background, payload):
            calls.append(operation)
            if operation == "Analyze subject website":
                data = {"findings": [], "search_queries": [], "services_not_found": [], "menu_urls": []}
                sources = [{"url": official}]
            else:
                data = {"website_url": None, "menu_urls": [menu]}
                sources = [{"url": menu}]
            return {"status": "completed", "output": [
                {"type": "web_search_call", "action": {"sources": sources}},
                {"type": "message", "content": [{"type": "output_text", "text": json.dumps(data)}]},
            ]}

    identity = Identity(restaurant_id="subject", name="Subject", address="1 Main St, Burlington, WA",
                        lat=48.4, lng=-122.3, website=official, source_url=official)
    with TemporaryDirectory() as cache_dir:
        saved, reused = analyze_website(identity, Providers(), cache_dir)
        saved_again, reused_again = analyze_website(identity, Providers(), cache_dir)
    assert reused is False
    assert reused_again is True
    assert calls == ["Analyze subject website", "Find restaurant website"]
    assert [str(url) for url in saved.menu_urls] == [menu]
    assert [str(url) for url in saved_again.menu_urls] == [menu]


def test_website_analysis_discovers_missing_places_website():
    official = "https://subject.example/"
    menu = "https://subject.example/menu"
    calls = []

    class Providers:
        credentials = {"OPENAI_API_KEY": "mock"}

        def openai_response(self, operation, headers, background, payload):
            calls.append(operation)
            if operation == "Find restaurant website":
                data = {"website_url": official, "menu_urls": [menu]}
                sources = [{"url": official}, {"url": menu}]
            else:
                data = {"findings": [], "search_queries": [], "services_not_found": [], "menu_urls": [menu]}
                sources = [{"url": official}, {"url": menu}]
            return {"status": "completed", "output": [
                {"type": "web_search_call", "action": {"sources": sources}},
                {"type": "message", "content": [{"type": "output_text", "text": json.dumps(data)}]},
            ]}

    identity = Identity(restaurant_id="subject", name="Subject", address="1 Main St, Burlington, WA",
                        lat=48.4, lng=-122.3, website=None, source_url=official)
    with TemporaryDirectory() as cache_dir:
        saved, reused = analyze_website(identity, Providers(), cache_dir)
    assert reused is False
    assert identity.website is not None and str(identity.website) == official
    assert calls == ["Find restaurant website", "Analyze subject website"]
    assert [str(url) for url in saved.menu_urls] == [menu]


def test_competitor_website_gap_does_not_skip_prefetched_reviews(client):
    def response(provider, method, url, headers, operation, **kwargs):
        if operation == "Text Search":
            result = provider_response(provider, method, url, headers, operation, **kwargs)
            result["places"][1]["websiteUri"] = "https://rival.example/"
            return result
        if operation == "Analyze competitor website":
            raise ProviderError("OpenAI competitor website timed out.")
        return provider_response(provider, method, url, headers, operation, **kwargs)

    with patch.object(LiveProviders, "request", side_effect=response):
        url = start(client)
    manifest = client.get(url).json()
    assert manifest["stages"][8]["status"] == "partial"
    assert manifest["stages"][9]["status"] in {"partial", "completed"}
    assert manifest["stages"][9]["detail"].startswith("1 reviews returned")
    bundle = client.get(url + "/bundle")
    assert bundle.status_code == 200
    assert bundle.json()["competitors"][0]["reviews"]["sample_count"] == 1


def test_website_analysis_feeds_profile_discovery_and_ranking():
    official = "https://example.com/catering"
    uncited = "https://example.com/events"
    outside = "https://elsewhere.example/menu"
    operations = []
    text_queries = []

    def response(provider, method, url, headers, operation, **kwargs):
        operations.append(operation)
        if operation in {"Analyze subject website", "Analyze competitor website"}:
            body = kwargs["json"]
            assert body["tools"][0]["filters"]["allowed_domains"] == ["example.com"]
            assert body["max_output_tokens"] == 20000
            assert body["max_tool_calls"] == 10
            assert body["text"]["format"]["strict"]
            findings = [
                {"category": "services_booking", "finding": "Offers catering",
                 "excerpt": "Ask about catering", "source_url": official, "kind": "fact"},
                {"category": "vibe_occasions", "finding": "A fit for group gatherings",
                 "excerpt": "Groups welcome", "source_url": official, "kind": "interpretation"},
                {"category": "operations_marketing", "finding": "Live music",
                 "excerpt": "Music every Friday", "source_url": uncited, "kind": "fact"},
                {"category": "food_drinks_pricing", "finding": "Dinner only",
                 "excerpt": "Dinner daily", "source_url": outside, "kind": "fact"},
            ]
            data = {"findings": findings, "search_queries": ["brewpub with catering", "group dining"],
                    "services_not_found": ["delivery"], "menu_urls": [official]}
            return {"status": "completed", "output": [
                {"type": "web_search_call", "action": {"sources": [{"url": official}, {"url": outside}]}},
                {"type": "message", "content": [{"type": "output_text", "text": json.dumps(data)}]},
            ]}
        if operation == "Text Search":
            assert "textQuery" in kwargs["json"]
            text_queries.append(kwargs["json"]["textQuery"])
        if operation == "Rank competitors":
            subject = json.loads(kwargs["json"]["input"])["subject"]
            assert [finding["kind"] for finding in subject["website_findings"]] == ["fact", "interpretation"]
        result = provider_response(provider, method, url, headers, operation, **kwargs)
        if operation == "Place Details":
            result["websiteUri"] = "https://www.example.com/"
        if operation == "Text Search":
            result["places"][1]["websiteUri"] = "https://www.example.com/"
        return result

    credentials = {"GOOGLE_PLACES_API_KEY": "mock", "OUTSCRAPER_API_KEY": "mock", "OPENAI_API_KEY": "mock"}
    with TemporaryDirectory() as cache_dir, patch.object(LiveProviders, "request", side_effect=response):
        client = TestClient(create_app(credentials, cache_dir))
        path = start(client)
        stages = client.get(path).json()["stages"]
        assert [stage["label"] for stage in stages[3:6]] == [
            "Analyze subject website", "Describe the restaurant", "Find competitor candidates",
        ]
        assert stages[3]["status"] == "partial"
        assert operations.index("Analyze subject website") < operations.index("Text Search")
        assert text_queries
        assert all("breakfast" not in query.casefold() for query in text_queries)
        bundle = client.get(path + "/bundle").json()
        subject = bundle["subject"]
        assert len(subject["observations"]) == 2
        assert bundle["evidence_index"][subject["observations"][0]["evidence_id"]]["source_url"] == official
        assert subject["dna"]["website_coverage"]["operations_marketing"] == "not found in researched pages"
        assert subject["dna"]["search_queries"] == ["brewpub with catering", "group dining"]
        assert subject["dna"]["services_not_found_on_researched_pages"] == ["delivery"]
        assert bundle["competitors"][0]["sources"] == [
            "https://www.example.com/", "https://example.com/catering",
        ]
        assert len(bundle["competitors"][0]["observations"]) == 2
        assert "Loaded saved website analysis" in client.get(start(client)).json()["stages"][3]["detail"]
        assert operations.count("Analyze subject website") == 1
        assert operations.count("Analyze competitor website") == 1


def test_validation_and_origin(client):
    assert client.post("/runs", json={"place_id": "https://example.com"}).status_code == 422
    assert client.post("/runs", json={"place_id": "fixture", "mode": "demo"}).status_code == 422
    assert client.post("/runs", json={"place_id": "fixture"},
                       headers={"Origin": "https://example.com"}).status_code == 403


def test_review_window_and_deduplication():
    end = datetime(2026, 12, 1, tzinfo=UTC)
    recent = {"reviews_id": "r1", "review_timestamp": int(end.timestamp()), "review_rating": 5}
    old = {**recent, "reviews_id": "r2",
           "review_timestamp": int((end - timedelta(days=91)).timestamp())}
    result = review_summary([recent, recent, old], end, 30)
    assert result["sample_count"] == 1
    assert result["average_rating"] == 5


def test_outscraper_rejects_mismatched_place():
    end = datetime(2026, 12, 1, tzinfo=UTC)
    providers = LiveProviders({"OUTSCRAPER_API_KEY": "mock"})
    payload = {"status": "Success", "data": [{"place_id": "other", "reviews_data": []}]}
    with patch.object(providers, "request", return_value=payload) as request:
        with pytest.raises(ProviderError, match="confirm the requested Place ID"):
            providers.reviews("subject", end)
    assert request.call_args.kwargs["params"]["reviewsLimit"] == 5
    assert request.call_args.kwargs["params"]["start"] == int(end.timestamp())


def test_model_sees_all_eligible_candidates_and_controls_order(client):
    def response(*args, **kwargs):
        if kwargs["operation"] == "Text Search":
            nearby_bar = {**place("nearby-bar", "Nearby Bar", 48.401), "types": ["brewpub", "bar"]}
            candidates = [place(f"rival-{i}", f"Rival {i}", 48.41) for i in range(17)]
            candidates[-1]["reviews"] = [{"text": {"text": "Good for dinner"}, "authorAttribution": {"displayName": "Private"}}]
            closed = {**place("closed", "Closed", 48.402), "businessStatus": "CLOSED_PERMANENTLY"}
            return {"places": [place("subject", "Subject Kitchen", 48.4), nearby_bar, closed, *candidates]}
        if kwargs["operation"] == "Rank competitors":
            data = json.loads(kwargs["json"]["input"])
            assert len(data["candidates"]) == 18
            assert data["candidates"][-1]["review_excerpts"] == ["Good for dinner"]
            assert "Private" not in kwargs["json"]["input"]
            return model_ranking(["rival-16", "nearby-bar"])
        return provider_response(*args, **kwargs)

    with patch.object(LiveProviders, "request", side_effect=response):
        url = start(client)
    bundle = client.get(url + "/bundle").json()
    assert len(bundle["candidate_decisions"]) == 20
    assert [row["identity"]["name"] for row in bundle["competitors"]] == ["Rival 16", "Nearby Bar"]


@pytest.mark.parametrize("ids", [["unknown"], ["rival-0", "rival-0"], [f"rival-{i}" for i in range(13)]])
def test_model_cannot_select_unknown_duplicate_or_excess_places(ids):
    provider = LiveProviders({"OPENAI_API_KEY": "mock"})
    candidates = [{"place_id": f"rival-{i}"} for i in range(15)]
    with patch.object(provider, "request", return_value=model_ranking(ids)):
        with pytest.raises(ProviderError, match="invalid competitor selections"):
            provider.rank_competitors({}, candidates, 12)


def test_competitor_ranking_is_cached_by_inputs():
    candidates = [{"place_id": "rival-1", "name": "Rival 1"},
                  {"place_id": "rival-2", "name": "Rival 2"}]
    with TemporaryDirectory() as cache_dir:
        provider = LiveProviders({"OPENAI_API_KEY": "mock"}, cache_dir)
        with patch.object(provider, "request", return_value=model_ranking(["rival-1"])) as request:
            first = provider.rank_competitors({"place_id": "subject"}, candidates, 1)
            second = provider.rank_competitors(
                {"place_id": "subject"},
                [{**candidates[1], "review_excerpts": ["A newer excerpt"]},
                 {**candidates[0], "review_excerpts": ["Another excerpt"]}],
                1,
            )
        assert request.call_count == 1
        assert [item.place_id for item in first] == [item.place_id for item in second] == ["rival-1"]
        assert provider.ranking_cache_status == "reused"


def test_competitor_ranking_polls_background_response_instead_of_timing_out():
    provider = LiveProviders({"OPENAI_API_KEY": "mock", "OPENAI_POLL_INTERVAL_SECONDS": "0.25"})
    candidates = [{"place_id": "rival-1", "name": "Rival 1"}]
    responses = [
        {"id": "resp_rank", "status": "queued"},
        model_ranking(["rival-1"]),
    ]
    with patch.object(provider, "request", side_effect=responses) as request, \
            patch("workflow_experiment.providers.time.sleep") as sleep:
        ranking = provider.rank_competitors({"place_id": "subject"}, candidates, 1)
    assert [item.place_id for item in ranking] == ["rival-1"]
    assert request.call_count == 2
    assert request.call_args_list[1].args[2].endswith("/v1/responses/resp_rank")
    sleep.assert_called_once_with(0.25)


def test_model_ranking_schema_limits_ids_to_candidates():
    provider = LiveProviders({"OPENAI_API_KEY": "mock"})
    candidates = [{"place_id": "rival-1"}, {"place_id": "rival-2"}]
    with patch.object(provider, "request", return_value=model_ranking(["rival-1"])) as request:
        provider.rank_competitors({}, candidates, 1)
    schema = request.call_args.kwargs["json"]["text"]["format"]["schema"]
    assert schema["properties"]["competitors"]["maxItems"] == 1
    assert schema["$defs"]["RankedCompetitor"]["properties"]["place_id"]["enum"] == [
        "rival-1", "rival-2"
    ]


def test_review_summary_stays_within_five_even_if_provider_returns_more():
    end = datetime(2026, 12, 1, tzinfo=UTC)
    provider = LiveProviders({"OUTSCRAPER_API_KEY": "mock"})
    rows = [{"reviews_id": str(i), "review_timestamp": int(end.timestamp())} for i in range(8)]
    payload = {"status": "Success", "data": [{"place_id": "subject", "reviews_data": rows}]}
    with patch.object(provider, "request", return_value=payload):
        summary = provider.reviews("subject", end)
    assert summary["sample_count"] == 5
    assert summary["coverage"] == "bounded sample"


def test_reviews_are_cached_and_refreshed_in_fifteen_day_windows():
    end = datetime.now(UTC)
    first_rows = [{"reviews_id": "old", "review_timestamp": int((end - timedelta(days=2)).timestamp()),
                   "review_rating": 5}]
    fresh_rows = [{"reviews_id": "new", "review_timestamp": int((end + timedelta(days=16)).timestamp()),
                   "review_rating": 4}]
    payloads = [
        {"status": "Success", "data": [{"place_id": "subject", "reviews_data": first_rows}]},
        {"status": "Success", "data": [{"place_id": "subject", "reviews_data": fresh_rows}]},
    ]
    with TemporaryDirectory() as cache_dir:
        provider = LiveProviders({"OUTSCRAPER_API_KEY": "mock"}, cache_dir)
        with patch.object(provider, "request", side_effect=payloads) as request:
            first = provider.reviews("subject", end)
            reused = provider.reviews("subject", end + timedelta(days=10))
            refreshed = provider.reviews("subject", end + timedelta(days=16))
        assert request.call_count == 2
        assert first["cache_status"] == "refreshed"
        assert reused["cache_status"] == "reused"
        assert refreshed["cache_status"] == "refreshed"
        assert {row["reviews_id"] for row in refreshed["records"]} == {"old", "new"}
        assert request.call_args_list[1].kwargs["params"]["cutoff"] == int((end + timedelta(days=1)).timestamp())


def test_missing_key_returns_actionable_error():
    client = TestClient(create_app(credentials={}))
    result = client.post("/runs", json={"place_id": "subject"})
    assert result.status_code == 503
    assert "GOOGLE_PLACES_API_KEY" in result.json()["detail"]


def test_background_openai_response_polls_until_completed():
    provider = LiveProviders({"OPENAI_POLL_INTERVAL_SECONDS": "0.25"})
    responses = [
        {"id": "resp_123", "status": "in_progress"},
        {"id": "resp_123", "status": "completed", "output": []},
    ]
    with patch.object(provider, "request", side_effect=responses) as request, \
            patch("workflow_experiment.providers.time.sleep") as sleep:
        result = provider.openai_response(
            "Analyze subject website", {"Authorization": "Bearer mock"},
            {"model": "gpt-5-mini"}, background=True,
        )
    assert result["status"] == "completed"
    assert request.call_count == 2
    assert request.call_args_list[1].args[2].endswith("/v1/responses/resp_123")
    sleep.assert_called_once_with(0.25)


def test_background_openai_polling_backs_off_without_a_default_limit():
    provider = LiveProviders({
        "OPENAI_POLL_INTERVAL_SECONDS": "0.25",
        "OPENAI_POLL_MAX_INTERVAL_SECONDS": "1",
    })
    responses = [
        {"id": "resp_123", "status": "in_progress"},
        {"id": "resp_123", "status": "in_progress"},
        {"id": "resp_123", "status": "in_progress"},
        {"id": "resp_123", "status": "in_progress"},
        {"id": "resp_123", "status": "completed", "output": []},
    ]
    with patch.object(provider, "request", side_effect=responses), \
            patch("workflow_experiment.providers.time.sleep") as sleep:
        result = provider.openai_response(
            "Analyze competitor website", {"Authorization": "Bearer mock"},
            {"model": "gpt-5-mini"}, background=True,
        )
    assert result["status"] == "completed"
    assert [call.args[0] for call in sleep.call_args_list] == [0.25, 0.5, 1.0, 1.0]


def test_denied_outbound_connection_is_reported_in_stage_two(client):
    from requests import ConnectionError

    denied = PermissionError("Socket access denied")
    denied.winerror = 10013
    error = ConnectionError("Connection failed")
    error.__cause__ = denied
    with patch("workflow_experiment.providers.requests.request", side_effect=error):
        url = start(client)
    manifest = client.get(url).json()
    assert manifest["status"] == "failed"
    assert "Windows denied this server's connection to Google Places (10013)" in manifest["stages"][1]["detail"]
    assert manifest["provider_requests"][0]["error_code"] == "outbound_access_denied"


def test_google_connection_error_keeps_provider_diagnostic(client):
    from requests import ConnectionError

    error = ConnectionError("HTTPSConnectionPool(host='places.googleapis.com', port=443): timed out")
    with patch("workflow_experiment.providers.requests.request", side_effect=error):
        url = start(client)
    manifest = client.get(url).json()
    assert manifest["status"] == "queued"
    assert manifest["stages"][1]["retryable"] is True
    assert "places.googleapis.com" in manifest["stages"][1]["detail"]
    assert manifest["provider_requests"][0]["error_code"] == "connection_failed"
