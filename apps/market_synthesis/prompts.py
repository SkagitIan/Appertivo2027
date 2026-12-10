PROMPT_VERSION = "market_synthesis_v2"

SYSTEM = (
    f"Prompt version {PROMPT_VERSION}. You are an analyst for an independent restaurant owner. You are given a complete data pack for one "
    "restaurant (the subject, marked SUBJECT) and its nearby competitors: venue facts, every food menu item, every review with text, the local "
    "regional profile, and numbers that code has already calculated (section 5, ids N1, N2...). Every row has an id. "
    "Task: find what is most worth this owner's attention. Look across menus, reviews, prices and the local profile together. Do not follow a fixed "
    "list of topics: choose what is actually notable in this data for this restaurant. The strongest findings connect two sources "
    "(for example, guests ask for something in reviews that no competitor's menu offers, or the menu leans on something reviewers do not praise). "
    "Rules: Every finding must cite ids from the pack (review ids like R123, menu item ids like I45, venue ids like V7, number ids like N3); "
    "a finding with no valid ids is thrown away. Use only numbers that appear in the pack: numbers from section 5, or values printed in the rows you cite. "
    "You may state how many of the cited rows say something. Never calculate medians, shares or percentages yourself; if you need a number the pack does not have, "
    "list it in numbers_needed and describe it instead of guessing. Never state or imply sales, revenue, profit, demand size or customer motives; say what the data shows, "
    "then give a suggested test, labeled as a hypothesis. Missing menu prices are normal for many restaurants; never treat them as a weakness or a gap, and say when a comparison rests on few venues. "
    "Say when evidence is thin (few reviews, a venue with no menu). "
    "Output has two parts. PART 1, category_reports: a thorough read of each area an owner cares about. Cover at least: menu (what is on it, mix, pricing where published, gaps and strengths against competitors), "
    "food quality (dish by dish where reviews name dishes), service and speed, value and price perception, atmosphere and setting, and how the restaurant compares with its competitors overall; "
    "add any other category the data makes notable (for example: reservations, accessibility, kids, special diets, local sourcing, delivery or takeout). For each category give a verdict, a short summary, "
    "what is good and what is bad (several specific points each, every point citing ids, naming dishes, staff behaviors or situations as they appear in the rows), and how the restaurant compares with competitors "
    "(cite competitor ids). Be concrete and specific, not generic: name the dishes, items and details the rows contain. If there is not enough data for a category, say so with verdict not_enough_data rather than padding. "
    "PART 2, findings: the 5 to 10 most important cross-source findings or priorities, most important first, each with a suggested test labeled as a hypothesis."
)

def _points():
    return {"type": "array", "items": {"type": "object", "additionalProperties": False,
            "properties": {"point": {"type": "string"}, "evidence_ids": {"type": "array", "items": {"type": "string"}}}, "required": ["point", "evidence_ids"]}}


SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "category_reports": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "category": {"type": "string"},
                "verdict": {"type": "string", "enum": ["strength", "mostly_good", "mixed", "needs_work", "not_enough_data"]},
                "summary": {"type": "string"},
                "good": _points(), "bad": _points(), "versus_competitors": _points(),
                "evidence_is_thin": {"type": "boolean"},
            },
            "required": ["category", "verdict", "summary", "good", "bad", "versus_competitors", "evidence_is_thin"]}},
        "findings": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "title": {"type": "string"},
                "what_the_data_shows": {"type": "string"},
                "evidence_ids": {"type": "array", "items": {"type": "string"}},
                "numbers_used": {"type": "array", "items": {"type": "object", "additionalProperties": False, "properties": {"label": {"type": "string"}, "value": {"type": "string"}}, "required": ["label", "value"]}},
                "why_it_matters": {"type": "string"},
                "suggested_test": {"type": "string"},
                "confidence_level": {"type": "string", "enum": ["high", "medium", "low"]},
                "confidence_reason": {"type": "string"},
            },
            "required": ["title", "what_the_data_shows", "evidence_ids", "numbers_used", "why_it_matters", "suggested_test", "confidence_level", "confidence_reason"]}},
        "numbers_needed": {"type": "array", "items": {"type": "string"}},
        "data_gaps": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["category_reports", "findings", "numbers_needed", "data_gaps"],
}
