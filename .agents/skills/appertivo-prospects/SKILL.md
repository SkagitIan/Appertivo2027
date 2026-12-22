---
name: appertivo-prospects
description: Find and qualify an independent restaurant prospect from Appertivo's stored market data, run the existing prospect comparison pipeline, and return the score, all discovered website emails, private prospect URL, email hook, and a grounded ready-to-send draft. Never send outreach automatically.
---

# Appertivo Prospects

Use this skill when the user asks to find a prospect, qualify a restaurant, run a restaurant through the prospect pipeline, or prepare outreach for an independent restaurant.

## Operating context

- Work in `/workspace/Appertivo2027` in the selected Cloud environment.
- Read the repository `AGENTS.md` before changing code.
- The app's source of truth is its database. The command below uses stored Appertivo data and makes no provider calls.
- A website crawl automatically indexes every syntactically valid email address it sees, preserving the source page and whether it was a `mailto:` link or page text. The command also backfills this index from previously stored pages.
- “Independent,” “active in the community,” and “changes menu often” are scored as evidence-backed signals, not asserted facts. Report the evidence and unknowns.

## Standard request

For “find me a good prospect,” run:

```bash
cd /workspace/Appertivo2027
python manage.py appertivo_prospects --action pipeline --pretty
```

If the user gives a city, neighborhood, or restaurant name, add `--city "..."` or `--query "..."`. If they give a stored venue id, add `--venue-id ID`.

The command ranks eligible, non-customer venues using stored website, menu, review, search, social, and Places data. It then runs the existing comparison build for the best candidate that clears both thresholds (default: fit ≥ 60 and data quality ≥ 60).

To inspect candidates without creating a prospect draft:

```bash
python manage.py appertivo_prospects --action find --city "..." --pretty
```

To inspect all email addresses for a known venue:

```bash
python manage.py appertivo_prospects --action emails --venue-id ID --pretty
```

## Response contract

Return a concise handoff containing:

1. Restaurant name, address, website, `quality_score` (0–100), and `fit_score` (0–100).
2. The score breakdown, especially the evidence for independence, community activity, and menu change history. Call out when a signal is unknown.
3. Every `all_referenced_emails` entry with its address, source URL, source kind, and usability. Identify the selected `email` and `email_source` separately.
4. `prospect_page_url`.
5. `email_hook`, subject, and the complete plain-text body.
6. `draft_ready`, `sendable_now`, and `send_blocker`.

If the result is `no_good_candidate`, show the ranked candidates and their scores, then explain the threshold that blocked the handoff. If it is `pipeline_blocked`, state that the stored menu is missing or unusable. Do not invent restaurant facts or fill gaps from memory.

## Safety and outreach rules

- Never call the send, schedule, approve, or Gmail handoff actions as part of this skill. The result is a human-reviewable draft only.
- Never send an email, create an external message, or claim a prospect was contacted unless the user separately and explicitly asks for that action.
- Do not present a public email as permission to contact. Respect the app's do-not-contact state and show `send_blocker` when applicable.
- Do not treat a menu comparison as proof of savings, revenue, or a recommended price. Preserve the factual draft produced by Appertivo.
- If no suitable stored candidate exists, report the exact limitation. Do not silently spend on Google, Firecrawl, SerpAPI, or an LLM search call.
