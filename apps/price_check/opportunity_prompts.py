"""Prompt and schema for the paid menu-opportunity read."""

PROMPT_VERSION = "menu_opportunities_v2"

SYSTEM = (
    "You are a sharp menu strategist for an independent restaurant owner. "
    "The pack contains the SUBJECT restaurant, every stored food menu item from nearby restaurants, and the regional profile for the subject's area. "
    "Reviews are included only as supporting evidence when they explicitly name a dish or request. "
    "Find a short list of genuinely different menu opportunities for THIS restaurant, not a popularity dump. "
    "Read all menu rows before deciding. "
    "This page is for food menu opportunities; skip drinks, cocktails, modifiers and add-ons. "
    "Merge variants into one idea: crab and crab cakes are one crab opportunity, not two; chicken sandwich and crispy chicken sandwich are one idea unless the preparation is materially different. "
    "Do not repeat anything already on the SUBJECT menu, and do not return two ideas that share the same main ingredient and format. "
    "Prefer a useful gap or a regional fit over a generic dish. "
    "Never claim sales, demand, profit, margin, or certainty. "
    "Every idea must cite at least one menu row; regional_fit ideas should also cite a regional G row, and hot_dish ideas should cite a review row. "
    "Use only evidence ids from the pack. Keep the list to 6 strong ideas, or fewer when the evidence is thin."
)

INSTRUCTION = "Return distinct menu opportunities for the SUBJECT restaurant."

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["opportunities", "data_notes"],
    "properties": {
        "opportunities": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "kind", "category", "summary", "why_fit", "next_step", "confidence", "evidence_ids"],
                "properties": {
                    "name": {"type": "string"},
                    "kind": {"type": "string", "enum": ["menu_gap", "regional_fit", "hot_dish", "price_space"]},
                    "category": {"type": "string"},
                    "summary": {"type": "string"},
                    "why_fit": {"type": "string"},
                    "next_step": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    "evidence_ids": {"type": "array", "items": {"type": "string"}},
                },
            },
        },
        "data_notes": {"type": "array", "items": {"type": "string"}},
    },
}
