from urllib.parse import urlsplit

from django.db.models import Q
from django.utils import timezone

from ..models import AnalysisInput, AnalysisRun, EvidenceRecord, Finding, Menu, ProductMatch


def web_url(value):
    try:
        parsed = urlsplit(value)
        if parsed.scheme in ("https", "http") and parsed.hostname:
            return value
    except (ValueError, TypeError):
        pass
    return ""


def evidence_ids(references):
    ids = []
    for reference in references:
        if isinstance(reference, str) and reference.startswith("evidence:"):
            value = reference.removeprefix("evidence:")
            if value.isascii() and value.isdecimal() and len(value) < 19:
                ids.append(int(value))
    return ids


def published_report(run):
    now = timezone.now()
    findings = list(run.findings.filter(status=Finding.Status.PUBLISHED))
    recommendations = list(run.recommendations.filter(status="published"))
    cohort = [row for row in run.competitor_cohort if row.get("restaurant_id") != run.subject_id]
    eligible_ids = {run.subject_id, *(row.get("restaurant_id") for row in cohort)}

    allowed_evidence = EvidenceRecord.objects.filter(may_show_in_report=True).filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=now)
    )
    evidence = {
        row.pk: web_url(row.source_url)
        for row in allowed_evidence.filter(
            pk__in={pk for item in [*findings, *recommendations] for pk in evidence_ids(item.evidence_references)},
        ).filter(Q(restaurant_id__in=eligible_ids) | Q(restaurant_id__isnull=True))
    }

    def sources(item):
        return list(dict.fromkeys(
            evidence[pk] for pk in evidence_ids(item.evidence_references) if evidence.get(pk)
        ))

    frozen_menus = run.inputs.filter(
        input_type="menu", object_type="Menu", availability=AnalysisInput.Availability.ELIGIBLE,
    ).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
    frozen_menu_ids = [
        int(pk) for pk in frozen_menus.values_list("object_id", flat=True)
        if pk.isascii() and pk.isdecimal() and len(pk) < 19
    ]
    menus = Menu.objects.filter(
        pk__in=frozen_menu_ids,
        restaurant_id__in=eligible_ids,
    ).exclude(status__in=("expired", "conflicting")).filter(
        Q(source_evidence__isnull=True) | Q(source_evidence__in=allowed_evidence)
    ).prefetch_related("items")

    menu_ids = set()
    menu_items = {}
    for menu in menus:
        menu_ids.add(menu.id)
        items = menu_items.setdefault(menu.restaurant_id, [])
        items.extend({
            "name": item.original_name,
            "category": item.section or item.normalized_category,
            "price": f"{item.currency} {item.base_price}" if item.base_price is not None else "",
            "source": web_url(menu.source_url),
        } for item in menu.items.all() if not item.conflict_flag)

    matches = run.product_matches.filter(
        match_type__in=(ProductMatch.MatchType.EXACT, ProductMatch.MatchType.COMPARABLE),
        subject_item__menu_id__in=menu_ids, competitor_item__menu_id__in=menu_ids,
        subject_item__menu__restaurant_id=run.subject_id,
        competitor_id__in=eligible_ids - {run.subject_id},
        subject_item__conflict_flag=False, competitor_item__conflict_flag=False,
    ).select_related("subject_item", "competitor_item", "competitor").order_by(
        "subject_item__original_name", "competitor__name"
    )
    comparisons = []
    prices = []
    for match in matches[:100]:
        row = {
            "title": match.subject_item.original_name,
            "detail": f"{match.competitor_item.original_name} · {match.competitor.name}",
            "price": (
                f"{match.competitor_item.currency} {match.competitor_price}"
                if match.competitor_price is not None else ""
            ),
            "subject_price": (
                f"{match.subject_item.currency} {match.subject_price}"
                if match.subject_price is not None else ""
            ),
        }
        comparisons.append(row)
        if row["price"] and row["subject_price"] and match.subject_item.currency == match.competitor_item.currency:
            prices.append(row)

    def finding_card(item):
        return {
            "title": item.title,
            "detail": item.description,
            "note": " ".join(str(note) for note in item.limitations if isinstance(note, str)),
            "sources": sources(item),
        }

    return {
        "name": run.subject.name,
        "location": ", ".join(filter(None, (run.subject.city, run.subject.region))),
        "date": timezone.localdate(run.published_at).isoformat(),
        "partial": run.status == AnalysisRun.Status.PARTIAL,
        "subject_items": menu_items.get(run.subject_id, []),
        "competitors": [{
            "name": row.get("name", ""), "label": str(row.get("classification", "")).title(),
            "items": menu_items.get(row.get("restaurant_id"), []),
        } for row in cohort],
        "comparisons": comparisons,
        "price_comparisons": prices,
        "highlights": [finding_card(item) for item in findings[:3]],
        "menu_facts": [finding_card(item) for item in findings if item.domain == "menu"],
        "reviews": [finding_card(item) for item in findings if item.domain == "customer_experience"],
        "market": [finding_card(item) for item in findings if item.domain not in ("menu", "customer_experience")],
        "ideas": [{
            "key": str(item.pk), "title": item.title, "detail": item.rationale,
            "action": item.action, "sources": sources(item),
        } for item in recommendations],
    }
