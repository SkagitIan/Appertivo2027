"""Stage 3 of review analysis: compare the subject with its competitors.

3a. Code calculates facts from the per-restaurant summaries (rates first, then
    the competitor median and range, so each restaurant counts equally).
3b. One AI call turns the facts into findings and opportunities, citing fact IDs.
3c. Code validates every citation, overwrites numbers with its own, and labels
    each finding recurring / early signal / single-restaurant from the counts.
"""
import json
from statistics import median

from django.conf import settings

from apps.review_analysis.models import MarketReport, VenueReviewSummary
from apps.review_analysis.prompts import PROMPT_VERSIONS, REVIEW_MARKET_SYSTEM
from apps.review_analysis.services.budget import reserve_ai_call
from apps.review_analysis.services.menu_facts import KINDS as MENU_KINDS, build_menu_facts, validate_menu_findings

SCHEMA_VERSION = "1.0"
PROMPT_VERSION = PROMPT_VERSIONS["review_market"]
FINDING_TYPES = ["common_strength", "common_frustration", "guest_request", "differentiator", "subject_strength", "subject_gap", "emerging_change"]
SUBJECT_STATUSES = ["strength", "gap", "shared_issue", "not_observed", "not_comparable"]
BASES = ["cross_market_frustration", "unmet_guest_request", "subject_differentiator", "competitor_signature", "emerging_change"]
INTERPRETATIONS = ["hypothesis", "observation"]
PATTERNS = ["recurring_market_pattern", "early_signal", "single_restaurant", "subject_only"]
PROMPT_ROWS_PER_RESTAURANT = 8


class MarketReportError(ValueError):
    pass


def _strings():
    return {"type": "array", "items": {"type": "string"}}


MARKET_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "market_findings": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "fact_id": {"type": "string"}, "finding_type": {"type": "string", "enum": FINDING_TYPES},
                "topic": {"type": "string"}, "finding": {"type": "string"},
                "restaurants_supporting": _strings(), "distinct_review_count": {"type": "integer"},
                "subject_status": {"type": "string", "enum": SUBJECT_STATUSES},
                "evidence_review_ids": _strings(), "counterevidence_restaurants": _strings(),
            },
            "required": ["fact_id", "finding_type", "topic", "finding", "restaurants_supporting", "distinct_review_count", "subject_status", "evidence_review_ids", "counterevidence_restaurants"],
        }},
        "subject_opportunities": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "fact_id": {"type": "string"}, "opportunity": {"type": "string"}, "basis": {"type": "string", "enum": BASES},
                "supporting_restaurants": _strings(), "subject_evidence_review_ids": _strings(),
                "competitor_evidence_review_ids": _strings(), "interpretation": {"type": "string", "enum": INTERPRETATIONS},
            },
            "required": ["fact_id", "opportunity", "basis", "supporting_restaurants", "subject_evidence_review_ids", "competitor_evidence_review_ids", "interpretation"],
        }},
        "menu_findings": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {"fact_id": {"type": "string"}, "topic": {"type": "string"}, "finding": {"type": "string"}, "interpretation": {"type": "string", "enum": INTERPRETATIONS}},
            "required": ["fact_id", "topic", "finding", "interpretation"],
        }},
    },
    "required": ["market_findings", "subject_opportunities", "menu_findings"],
}


def _collect(payload):
    """Map (kind, name) -> {rate, count, review_ids, evidence, topic, stance} for one restaurant summary."""
    rows = {}
    for item in payload["dish_findings"]:
        rows[("dish", item["dish"])] = dict(item, topic="dish", stance="")
    for item in payload["experience_findings"]:
        rows[("experience", f"{item['topic']}:{item['stance']}")] = dict(item)
    for item in payload["explicit_requests"]:
        rows[("request", item["request"].casefold())] = dict(item, stance="request", label=item["request"])
    for item in payload["occasions"]:
        rows[("occasion", item["occasion"])] = dict(item, topic="occasion", stance="", evidence=[])
    for item in payload["emerging_changes"]:
        rows[("change", f"{item['kind']}:{item['name']}:{item['direction']}")] = {
            "mention_rate": item["later_rate"], "mention_count": len(item["review_ids"]), "review_ids": item["review_ids"],
            "evidence": [], "topic": item["name"], "stance": item["direction"]}
    return rows


def pattern_label(competitor_count):
    if competitor_count >= settings.REVIEW_RECURRING_MIN_RESTAURANTS:
        return "recurring_market_pattern"
    if competitor_count >= settings.REVIEW_EARLY_SIGNAL_MIN_RESTAURANTS:
        return "early_signal"
    return "single_restaurant" if competitor_count == 1 else "subject_only"


def _position(subject_rate, competitor_median, competitor_count):
    if not competitor_count:
        return "subject_only" if subject_rate else "not_observed"
    if not subject_rate:
        return "not_observed_at_subject"
    if subject_rate > competitor_median:
        return "above_competitor_median"
    return "below_competitor_median" if subject_rate < competitor_median else "at_competitor_median"


# Share of the fact cap reserved for each group, so common topics cannot crowd out dishes, requests and the subject's own signals.
FACT_QUOTAS = (("subject", 0.30), ("dish", 0.20), ("request", 0.15), ("experience", 0.25), ("occasion", 0.05), ("change", 0.05))


def _common_first(fact):
    return (-fact["competitors_supporting"], -fact["competitor_distinct_reviews"], -fact["subject_distinct_reviews"], fact["kind"], fact["name"])


def select_facts(facts, cap):
    """Pick up to `cap` facts: a reserved share per group, then fill any leftover slots most-common first."""
    chosen, taken = [], set()

    def take(candidates, limit):
        for fact in candidates:
            if len(chosen) >= cap or limit <= 0:
                return
            if id(fact) not in taken:
                taken.add(id(fact))
                chosen.append(fact)
                limit -= 1

    for group, share in FACT_QUOTAS:
        limit = max(1, round(cap * share))
        if group == "subject":  # the subject's own strongest signals, whatever the competitors say
            pool = sorted((f for f in facts if f["subject_distinct_reviews"] > 0), key=lambda f: (-f["subject_distinct_reviews"], -f["competitors_supporting"], f["kind"], f["name"]))
        else:
            pool = sorted((f for f in facts if f["kind"] == group), key=_common_first)
        take(pool, limit)
    take(sorted(facts, key=_common_first), cap)
    return sorted(chosen, key=_common_first)


def compute_market_facts(run):
    """Return (facts, coverage). Each restaurant counts once; rates are compared, not pooled counts."""
    summaries = list(VenueReviewSummary.objects.filter(run=run).select_related("venue"))
    subject = next((s for s in summaries if s.venue_id == run.subject_id), None)
    if subject is None:
        raise MarketReportError("The subject has no review summary.")
    competitors = [s for s in summaries if s.venue_id != run.subject_id and s.reviews_analyzed > 0]
    if not competitors or subject.reviews_analyzed == 0:
        raise MarketReportError("Market comparison needs analyzed reviews for the subject and at least one competitor.")
    compared = [subject] + competitors
    collected = {s.venue_id: _collect(s.payload) for s in compared}
    keys = sorted({key for rows in collected.values() for key in rows})
    coverage = {str(s.venue_id): dict(s.payload["review_coverage"], name=s.venue.name, role=s.role) for s in compared}
    sampled = {str(s.venue_id) for s in compared if s.payload["review_coverage"]["sampled_or_capped"] is True}
    facts = []
    for key in keys:
        rates = {s.venue_id: (collected[s.venue_id].get(key) or {}).get("mention_rate") or 0.0 for s in compared}
        competitor_rates = [rates[s.venue_id] for s in competitors]
        supporting = [s for s in competitors if key in collected[s.venue_id]]
        subject_row = collected[subject.venue_id].get(key)
        total_reviews = sum(len(collected[s.venue_id][key]["review_ids"]) for s in supporting) + (len(subject_row["review_ids"]) if subject_row else 0)
        if total_reviews < settings.REVIEW_MARKET_MIN_REVIEWS:
            continue
        sample = next((collected[s.venue_id][key] for s in supporting), subject_row)
        facts.append({
            "kind": key[0], "name": key[1], "topic": sample["topic"], "stance": sample["stance"],
            "label": sample.get("label") or sample.get("dish") or key[1],
            "pattern": pattern_label(len(supporting)),
            "competitors_compared": len(competitors), "competitors_supporting": len(supporting),
            "restaurants_supporting": [str(s.venue_id) for s in supporting],
            "competitor_distinct_reviews": sum(len(collected[s.venue_id][key]["review_ids"]) for s in supporting),
            "subject_distinct_reviews": len(subject_row["review_ids"]) if subject_row else 0,
            "subject_rate": rates[subject.venue_id], "competitor_median_rate": round(median(competitor_rates), 4),
            "competitor_min_rate": min(competitor_rates), "competitor_max_rate": max(competitor_rates),
            "subject_position": _position(rates[subject.venue_id], median(competitor_rates), len(supporting)),
            "sampled_restaurants": sorted(sampled & ({str(s.venue_id) for s in supporting} | ({str(subject.venue_id)} if subject_row else set()))),
            "restaurant_rates": {str(rid): rate for rid, rate in rates.items()},
            "review_ids_by_restaurant": {str(s.venue_id): collected[s.venue_id][key]["review_ids"] for s in supporting},
            "subject_review_ids": subject_row["review_ids"] if subject_row else [],
            "examples": [q for s in supporting for q in collected[s.venue_id][key]["evidence"]][:3] or (subject_row["evidence"][:3] if subject_row else []),
        })
    facts = select_facts(facts, settings.REVIEW_MARKET_MAX_FACTS)
    for index, fact in enumerate(facts, start=1):
        fact["fact_id"] = f"f{index}"
    return facts, coverage


def _prompt(run, facts, coverage, menu_facts=()):
    compact = []
    for fact in facts:
        item = {k: fact[k] for k in ("fact_id", "kind", "label", "topic", "stance", "pattern", "competitors_compared", "competitors_supporting",
                                     "competitor_distinct_reviews", "subject_distinct_reviews", "subject_rate", "competitor_median_rate",
                                     "competitor_min_rate", "competitor_max_rate", "subject_position", "sampled_restaurants", "examples")}
        item["restaurants_supporting"] = fact["restaurants_supporting"]
        item["competitor_review_ids"] = {rid: ids[:PROMPT_ROWS_PER_RESTAURANT] for rid, ids in fact["review_ids_by_restaurant"].items()}
        item["subject_review_ids"] = fact["subject_review_ids"][:PROMPT_ROWS_PER_RESTAURANT]
        compact.append(item)
    restaurants = {rid: {k: info[k] for k in ("name", "role", "reviews_analyzed", "sampled_or_capped")} for rid, info in coverage.items()}
    return json.dumps({"subject_id": str(run.subject_id), "schema_version": SCHEMA_VERSION, "restaurants": restaurants, "facts": compact,
                       "menu_facts": [{k: f[k] for k in ("fact_id", "kind", "label", "numbers", "partly_inferred")} for f in menu_facts]}, ensure_ascii=False)


def _feedback_note(run):
    """The owner's thumbs, labeled, appended to the system prompt (empty when there are none)."""
    from apps.workspace.feedback import feedback_text

    block = feedback_text(run.organization) if run.organization_id else ""
    return "\n\n" + block if block else ""


def _gateway_call(run):
    def call(prompt):
        from apps.ai_engine.services.gateway import AIGateway
        reserve_ai_call(run)
        result = AIGateway().generate(
            prompt, task_category="structured", system_instruction=REVIEW_MARKET_SYSTEM + _feedback_note(run), response_schema=MARKET_SCHEMA,
            provider=run.review_provider or "openai", organization=run.organization, user=run.initiated_by,
            max_output_tokens=settings.REVIEW_EXTRACTION_MAX_OUTPUT_TOKENS)
        output = result.get("structured_output")
        if not isinstance(output, dict):
            raise MarketReportError("Provider returned no valid JSON (the response may have been cut off).")
        return output
    return call


def _clean_ids(requested, allowed):
    return sorted({str(item) for item in requested if str(item) in allowed}, key=lambda v: (len(v), v))


def validate_market_output(output, facts):
    """Return (findings, opportunities, rejected, adjusted). Code numbers always win."""
    if not isinstance(output, dict) or not isinstance(output.get("market_findings"), list) or not isinstance(output.get("subject_opportunities"), list):
        raise MarketReportError("Response is missing market_findings or subject_opportunities.")
    by_id = {fact["fact_id"]: fact for fact in facts}
    findings, opportunities, rejected, adjusted, seen = [], [], 0, 0, set()
    for item in output["market_findings"]:
        fact = by_id.get(item.get("fact_id")) if isinstance(item, dict) else None
        if fact is None or item.get("finding_type") not in FINDING_TYPES or item.get("subject_status") not in SUBJECT_STATUSES or not str(item.get("finding", "")).strip():
            rejected += 1
            continue
        all_ids = {rid for ids in fact["review_ids_by_restaurant"].values() for rid in ids} | set(fact["subject_review_ids"])
        evidence_ids = _clean_ids(item.get("evidence_review_ids", []), all_ids)
        if not evidence_ids or (item["fact_id"], item["finding_type"]) in seen:
            rejected += 1
            continue
        seen.add((item["fact_id"], item["finding_type"]))
        finding_type = item["finding_type"]
        if finding_type in {"common_strength", "common_frustration"} and fact["pattern"] != "recurring_market_pattern":
            if fact["pattern"] in {"single_restaurant", "subject_only"}:
                finding_type = "subject_strength" if fact["pattern"] == "subject_only" else "differentiator"
            adjusted += 1
        elif finding_type == "common_strength" and fact["subject_position"] == "not_observed_at_subject":
            adjusted += 1
        findings.append({
            "fact_id": fact["fact_id"], "finding_type": finding_type, "pattern": fact["pattern"], "topic": str(item.get("topic", ""))[:80],
            "finding": str(item["finding"]).strip()[:600], "restaurants_supporting": fact["restaurants_supporting"],
            "competitors_supporting": fact["competitors_supporting"], "competitors_compared": fact["competitors_compared"],
            "distinct_review_count": fact["competitor_distinct_reviews"] + fact["subject_distinct_reviews"],
            "subject_status": item["subject_status"], "subject_position": fact["subject_position"],
            "subject_rate": fact["subject_rate"], "competitor_median_rate": fact["competitor_median_rate"],
            "competitor_min_rate": fact["competitor_min_rate"], "competitor_max_rate": fact["competitor_max_rate"],
            "sampled_restaurants": fact["sampled_restaurants"], "evidence_review_ids": evidence_ids,
            "counterevidence_restaurants": _clean_ids(item.get("counterevidence_restaurants", []), set(fact["restaurant_rates"])),
        })
    for item in output["subject_opportunities"]:
        fact = by_id.get(item.get("fact_id")) if isinstance(item, dict) else None
        if fact is None or item.get("basis") not in BASES or item.get("interpretation") not in INTERPRETATIONS or not str(item.get("opportunity", "")).strip():
            rejected += 1
            continue
        competitor_ids = _clean_ids(item.get("competitor_evidence_review_ids", []), {rid for ids in fact["review_ids_by_restaurant"].values() for rid in ids})
        if not competitor_ids:
            rejected += 1
            continue
        interpretation = item["interpretation"] if fact["pattern"] == "recurring_market_pattern" else "hypothesis"
        adjusted += int(interpretation != item["interpretation"])
        opportunities.append({
            "fact_id": fact["fact_id"], "opportunity": str(item["opportunity"]).strip()[:600], "basis": item["basis"], "pattern": fact["pattern"],
            "supporting_restaurants": _clean_ids(item.get("supporting_restaurants", []), set(fact["restaurants_supporting"])) or fact["restaurants_supporting"],
            "subject_evidence_review_ids": _clean_ids(item.get("subject_evidence_review_ids", []), set(fact["subject_review_ids"])),
            "competitor_evidence_review_ids": competitor_ids, "interpretation": interpretation, "sampled_restaurants": fact["sampled_restaurants"],
        })
    return findings, opportunities, rejected, adjusted


def _menu_context(run):
    """Menu, price and local numbers plus the facts drawn from them. A failure here never blocks the review comparison."""
    from apps.menu_analysis.api import menu_market_numbers, regional_fit

    try:
        competitors = list(run.competitors.all())
        market, regional = menu_market_numbers(run.subject, competitors), regional_fit(run.subject, competitors)
        return {"market": market, "regional": regional, "facts": build_menu_facts(market, regional)}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:300], "facts": []}


def build_market_report(run, *, extractor=None):
    """Compute facts, ask the model to interpret them, validate, and save the report."""
    facts, coverage = compute_market_facts(run)
    context = _menu_context(run)
    menu_facts = context["facts"]
    findings, opportunities, rejected, adjusted, menu_findings = [], [], 0, 0, []
    if facts or menu_facts:
        call = extractor or _gateway_call(run)
        output = call(_prompt(run, facts, coverage, menu_facts))
        if facts:
            findings, opportunities, rejected, adjusted = validate_market_output(output, facts)
        menu_findings, menu_rejected = validate_menu_findings(output.get("menu_findings") if isinstance(output, dict) else None, menu_facts)
        rejected += menu_rejected
    payload = {
        "schema_version": SCHEMA_VERSION, "subject_id": str(run.subject_id), "prompt_version": PROMPT_VERSION,
        "competitor_count": len(coverage) - 1, "coverage": coverage,
        "market_findings": findings, "subject_opportunities": opportunities, "menu_findings": menu_findings,
    }
    report, _ = MarketReport.objects.update_or_create(
        run=run, defaults={"facts": facts, "menu_context": context, "payload": payload, "rejected_findings": rejected, "adjusted_findings": adjusted})
    return report
