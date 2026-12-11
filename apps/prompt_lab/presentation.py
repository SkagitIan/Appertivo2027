"""Turns a saved answer into something readable: finding cards, bullet lists and text, with evidence ids shown as labelled chips.

Pure formatting: no database writes, no provider calls. Everything user- or model-written is escaped.
"""
import re

from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe

ID = re.compile(r"^([VIRNMXGTA]\d+)\s*\|\s*(.*)$")
TITLE_KEYS = ("headline", "title", "name", "category", "join", "point")
SKIP_IN_FINDING = {"headline", "title", "subtitle", "evidence_ids", "numbers_used", "surprise_score", "owner_already_knows", "why_surprising", "next_step", "confidence_level", "confidence_reason", "confidence_capped"}


def row_labels(context_text):
    """{row id: first 160 characters of that row}, read from the pack text, so an id can be shown with what it points at."""
    labels = {}
    for line in (context_text or "").splitlines():
        match = ID.match(line.strip())
        if match:
            labels[match.group(1)] = match.group(2)[:160]
    return labels


def chips(ids, labels):
    out = []
    for i in ids or []:
        label = labels.get(str(i), "not found in the context")
        out.append(format_html('<span class="lab-chip" title="{}">{}</span>', label, i))
    return mark_safe(" ".join(out))


def text_html(text):
    """Small, safe markdown: paragraphs, - bullets, # headings, **bold**."""
    html, in_list = [], False
    for line in (text or "").splitlines():
        stripped = line.strip()
        bold = lambda s: re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escape(s))  # noqa: E731
        if stripped.startswith(("- ", "* ")):
            if not in_list:
                html.append("<ul>")
                in_list = True
            html.append(f"<li>{bold(stripped[2:])}</li>")
            continue
        if in_list:
            html.append("</ul>")
            in_list = False
        if stripped.startswith("#"):
            html.append(f"<h4>{bold(stripped.lstrip('#').strip())}</h4>")
        elif stripped:
            html.append(f"<p>{bold(stripped)}</p>")
    if in_list:
        html.append("</ul>")
    return mark_safe("".join(html))


def _score_chip(value):
    return format_html('<span class="lab-score">{}/5</span>', value) if value else ""


def finding_card(f, labels, dropped_reason=None):
    title = f.get("headline") or f.get("title") or "(untitled)"
    parts = [format_html('<div class="lab-card{}">', " is-dropped" if dropped_reason else "")]
    parts.append(format_html("<h4>{} {}</h4>", title, _score_chip(f.get("surprise_score"))))
    if f.get("subtitle"):
        parts.append(format_html('<p class="lab-sub">{}</p>', f["subtitle"]))
    if dropped_reason:
        parts.append(format_html('<p class="lab-drop">Dropped by the checks: {}</p>', dropped_reason))
    for key, value in f.items():
        if key in SKIP_IN_FINDING or value in ("", None, [], {}):
            continue
        parts.append(format_html("<p><span class=\"lab-key\">{}</span> {}</p>", key.replace("_", " "), value if not isinstance(value, (list, dict)) else render_value(value, labels)))
    if f.get("next_step"):
        parts.append(format_html('<p class="lab-next"><span class="lab-key">Next step</span> {}</p>', f["next_step"]))
    if f.get("owner_already_knows") or f.get("why_surprising"):
        parts.append(format_html('<p class="lab-meta">Owner already knows: <b>{}</b>. {}</p>', f.get("owner_already_knows", "?"), f.get("why_surprising", "")))
    if f.get("numbers_used"):
        parts.append(format_html('<p class="lab-meta">Numbers: {}</p>', "; ".join(f"{n.get('label')} = {n.get('value')}" for n in f["numbers_used"] if isinstance(n, dict))))
    if f.get("evidence_ids"):
        parts.append(format_html('<p class="lab-meta">Evidence: {}</p>', chips(f["evidence_ids"], labels)))
    if f.get("confidence_level"):
        parts.append(format_html('<p class="lab-meta">Confidence: <b>{}</b> {}</p>', f["confidence_level"], f.get("confidence_reason", "")))
    parts.append(mark_safe("</div>"))
    return mark_safe("".join(str(p) for p in parts))


def render_value(value, labels, key=""):
    """Any JSON value as readable HTML."""
    if isinstance(value, dict):
        if "evidence_ids" in value and any(k in value for k in TITLE_KEYS):
            return finding_card(value, labels)
        rows = [format_html("<dt>{}</dt><dd>{}</dd>", k.replace("_", " "), render_value(v, labels, k)) for k, v in value.items() if v not in ("", None, [], {})]
        return format_html("<dl class=\"lab-dl\">{}</dl>", mark_safe("".join(str(r) for r in rows)))
    if isinstance(value, list):
        if key == "evidence_ids" or (value and all(isinstance(v, str) and re.fullmatch(r"[VIRNMXGTA]\d+", v) for v in value)):
            return chips(value, labels)
        if value and all(isinstance(v, dict) for v in value):
            return mark_safe("".join(str(render_value(v, labels)) for v in value))
        return format_html("<ul>{}</ul>", mark_safe("".join(str(format_html("<li>{}</li>", render_value(v, labels))) for v in value))) if value else ""
    if isinstance(value, str):
        return text_html(value) if "\n" in value else escape(value)
    return escape(str(value))


def present(run):
    """What the result page shows: {kind, blocks}. kind is findings, json or text."""
    labels = row_labels(run.context_text)
    data = run.output_json
    if isinstance(data, dict) and isinstance(data.get("findings"), list):
        checked = run.checked or {}
        kept = checked.get("kept") if isinstance(checked.get("kept"), list) else data["findings"]
        dropped = checked.get("dropped") or []
        blocks = {
            "summary": {"returned": len(data["findings"]), "kept": len(kept) if "kept" in checked else None, "dropped": len(dropped), "skipped": checked.get("skipped")},
            "cards": [finding_card(f, labels) for f in kept],
            "dropped": [finding_card(d["finding"], labels, dropped_reason=d["reason"]) for d in dropped],
            "other": {k: render_value(v, labels, k) for k, v in data.items() if k != "findings" and v not in ("", None, [], {})},
        }
        return {"kind": "findings", "blocks": blocks}
    if data is not None:
        return {"kind": "json", "blocks": {"html": render_value(data, labels)}}
    return {"kind": "text", "blocks": {"html": text_html(run.output_text)}}


def plain_text(run, limit=60000):
    """A compact plain-text read of the answer, for the ops console (so a prompt can be tuned from a terminal)."""
    data = run.output_json
    if isinstance(data, dict) and isinstance(data.get("findings"), list):
        checked = run.checked or {}
        kept = checked.get("kept") if isinstance(checked.get("kept"), list) else data["findings"]
        lines = []
        for i, f in enumerate(kept, 1):
            lines.append(f"{i}. [{f.get('surprise_score', '-')}] {f.get('headline') or f.get('title')}: {f.get('subtitle', '')}\n   next: {f.get('next_step', '')}\n   evidence: {', '.join(f.get('evidence_ids') or [])}")
        for d in checked.get("dropped") or []:
            lines.append(f"x dropped: {(d['finding'].get('headline') or d['finding'].get('title') or '')[:80]} - {d['reason'][:160]}")
        return "\n".join(lines)[:limit]
    return (run.output_text or "")[:limit]
