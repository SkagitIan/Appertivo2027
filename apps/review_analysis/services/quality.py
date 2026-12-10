"""Automatic quality checks on a review-analysis export (pure code, no database, no provider calls).

Each check is a general rule that must hold for any restaurant, not a patch for one. `check_export(export)` returns violations:
{"rule", "severity" ("error" = wrong or unsupported, "warn" = suspicious), "where", "message"}.
Run on saved exports with `python manage.py check_export <file...>`; the test suite runs it on every file in tests/fixtures/.
"""
import re

MIN_GAP_MEDIAN_SHARE = 0.03
MIN_PRICED_VENUES = 3
MIN_REVIEWS_PER_VENUE = 5
RAW_RATIO = re.compile(r"(?<![\d.])0\.\d{3,}(?!\d)")
NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?")
UNSUPPORTED_WORDS = re.compile(r"\b(revenue|sales|profit|guarantee[sd]?|will increase|will boost|proven)\b", re.I)
POSITIONS = {"above_competitor_median", "below_competitor_median", "in_line_with_competitor_median"}


def _v(rule, severity, where, message):
    return {"rule": rule, "severity": severity, "where": where, "message": message}


def _numbers_in(value):
    """Every number inside a nested value, as floats (absolute, since the text says "below" instead of a minus)."""
    out = []
    if isinstance(value, bool) or value is None:
        return out
    if isinstance(value, (int, float)):
        out.append(abs(float(value)))
    elif isinstance(value, str):
        out += [abs(float(m)) for m in NUMBER.findall(value)]
    elif isinstance(value, dict):
        for v in value.values():
            out += _numbers_in(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            out += _numbers_in(v)
    return out


def _close(a, allowed):
    return any(abs(a - b) <= max(0.051, abs(b) * 0.001) for b in allowed)


def _check_run(export):
    run, report = export.get("run") or {}, (export.get("market_report") or {})
    out = []
    if run.get("status") != "complete":
        out.append(_v("run_complete", "error", "run", f"run status is {run.get('status')!r}, not complete"))
    if not report.get("report"):
        out.append(_v("report_present", "error", "market_report", "no market report"))
    for note in run.get("notes") or []:
        out.append(_v("run_notes", "warn", "run", str(note)[:200]))
    return out


def _check_market_findings(report):
    out = []
    fact_ids = {f.get("fact_id") for f in report.get("facts") or []}
    for i, f in enumerate((report.get("report") or {}).get("market_findings") or []):
        where = f"market_findings[{i}] {f.get('topic', '')}"
        if f.get("fact_id") not in fact_ids:
            out.append(_v("finding_cites_fact", "error", where, f"cites unknown fact {f.get('fact_id')!r}"))
        if not f.get("evidence_review_ids"):
            out.append(_v("finding_has_evidence", "error", where, "no evidence review ids"))
        lo, med, hi, mine = f.get("competitor_min_rate"), f.get("competitor_median_rate"), f.get("competitor_max_rate"), f.get("subject_rate")
        if None not in (lo, med, hi) and not (lo <= med <= hi):
            out.append(_v("rates_ordered", "error", where, f"min {lo}, median {med}, max {hi} are out of order"))
        pos = f.get("subject_position")
        if pos in POSITIONS and mine is not None and med is not None:
            if (pos == "above_competitor_median" and not mine > med) or (pos == "below_competitor_median" and not mine < med):
                out.append(_v("position_matches_rates", "error", where, f"says {pos} but subject rate {mine} vs median {med}"))
        if RAW_RATIO.search(f.get("finding", "")):
            out.append(_v("no_raw_ratios", "warn", where, "text shows a raw 0-1 ratio instead of a percentage"))
        if UNSUPPORTED_WORDS.search(f.get("finding", "")):
            out.append(_v("no_unsupported_claims", "error", where, "text claims sales, revenue, profit or a guarantee"))
    for i, o in enumerate((report.get("report") or {}).get("subject_opportunities") or []):
        where = f"subject_opportunities[{i}]"
        if o.get("interpretation") != "hypothesis":
            out.append(_v("opportunity_is_hypothesis", "error", where, f"interpretation is {o.get('interpretation')!r}"))
        # Opportunities drawn from a competitor's strength rest on competitor reviews; ones drawn from the subject's own complaints need subject reviews.
        evidence = "subject_evidence_review_ids" if o.get("basis") == "cross_market_frustration" else "competitor_evidence_review_ids"
        if not o.get(evidence):
            out.append(_v("opportunity_has_evidence", "error", where, f"no {evidence}"))
        if UNSUPPORTED_WORDS.search(o.get("opportunity", "")):
            out.append(_v("no_unsupported_claims", "error", where, "text claims sales, revenue, profit or a guarantee"))
    return out


def _check_menu_findings(report):
    out = []
    facts = {f["fact_id"]: f for f in (report.get("menu_context") or {}).get("facts") or [] if "fact_id" in f}
    seen = set()
    for i, f in enumerate((report.get("report") or {}).get("menu_findings") or []):
        where = f"menu_findings[{i}] {f.get('topic', '')}"
        fact = facts.get(f.get("fact_id"))
        if fact is None:
            out.append(_v("finding_cites_fact", "error", where, f"cites unknown fact {f.get('fact_id')!r}"))
            continue
        if f["fact_id"] in seen:
            out.append(_v("one_finding_per_fact", "error", where, "fact cited twice"))
        seen.add(f["fact_id"])
        if f.get("numbers") != fact.get("numbers"):
            out.append(_v("numbers_come_from_fact", "error", where, "finding numbers differ from the fact's numbers"))
        if not fact.get("observable") and f.get("interpretation") != "hypothesis":
            out.append(_v("unobservable_is_hypothesis", "error", where, "stated as observation but the fact is only a hypothesis"))
        text = f.get("finding", "")
        allowed = _numbers_in(fact.get("numbers"))
        stray = [n for n in _numbers_in(text) if not _close(n, allowed) and n != 0 and n > 12]
        if stray:
            out.append(_v("text_numbers_match_fact", "error", where, f"text has numbers not in the fact: {sorted(set(stray))}"))
        if RAW_RATIO.search(text):
            out.append(_v("no_raw_ratios", "warn", where, "text shows a raw 0-1 ratio instead of a percentage"))
        if UNSUPPORTED_WORDS.search(text):
            out.append(_v("no_unsupported_claims", "error", where, "text claims sales, revenue, profit or a guarantee"))
    return out


def _check_menu_facts(report):
    out = []
    facts = (report.get("menu_context") or {}).get("facts") or []
    for f in facts:
        where, nums, kind = f"fact {f.get('fact_id')} {f.get('kind')} {f.get('label')}", f.get("numbers") or {}, f.get("kind")
        if kind == "ingredient_gap" and (nums.get("competitor_median_share") or 0) < MIN_GAP_MEDIAN_SHARE:
            out.append(_v("gap_is_not_trivial", "error", where, f"competitor median share {nums.get('competitor_median_share')} is under {MIN_GAP_MEDIAN_SHARE}"))
        if kind in {"price_overall", "price_category", "price_protein"} and (nums.get("venues_with_price") or 0) < MIN_PRICED_VENUES:
            out.append(_v("price_needs_enough_venues", "error", where, f"only {nums.get('venues_with_price')} venues with prices"))
    prices = {f["fact_id"]: (f["numbers"].get("percent_vs_competitors"), f["kind"]) for f in facts if f.get("kind") in {"price_overall", "price_category", "price_protein"} and f.get("numbers", {}).get("percent_vs_competitors") is not None}
    overall = [p for p, k in prices.values() if k == "price_overall"]
    detail = [p for p, k in prices.values() if k != "price_overall"]
    if overall and len(detail) >= 2 and ((overall[0] < -5 and sum(p > 20 for p in detail) >= 2) or (overall[0] > 5 and sum(p < -20 for p in detail) >= 2)):
        out.append(_v("price_facts_agree", "warn", "menu_context", f"overall price is {overall[0]:+.1f}% but most category/protein prices point the other way: likely mixed courses"))
    for f in facts:
        for k, v in (f.get("numbers") or {}).items():
            if k.endswith("_percent") and k.replace("percent", "share") in f["numbers"] and v is not None and abs(v - f["numbers"][k.replace("percent", "share")] * 100) > 0.11:
                out.append(_v("percent_matches_share", "error", f"fact {f.get('fact_id')}", f"{k} does not equal {k.replace('percent', 'share')} x 100"))
    market = (report.get("menu_context") or {}).get("market") or {}
    cov = market.get("price_coverage") or {}
    if cov and cov.get("subject_priced_items") == 0 and any(f.get("kind", "").startswith("price_") and f["kind"] != "price_tier" for f in facts):
        out.append(_v("no_price_claims_without_prices", "error", "menu_context", "price facts exist but the subject menu has no prices"))
    return out


def _check_coverage(export):
    out = []
    for vid, c in ((export.get("market_report") or {}).get("report") or {}).get("coverage", {}).items():
        if c.get("role") == "competitor" and (c.get("reviews_analyzed") or 0) < MIN_REVIEWS_PER_VENUE:
            out.append(_v("enough_reviews_per_venue", "warn", f"coverage {c.get('name')}", f"only {c.get('reviews_analyzed')} reviews analyzed"))
    return out


def check_export(export):
    report = (export or {}).get("market_report") or {}
    return [*_check_run(export or {}), *_check_market_findings(report), *_check_menu_findings(report), *_check_menu_facts(report), *_check_coverage(export or {})]
