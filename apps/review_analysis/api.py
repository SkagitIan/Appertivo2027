"""The small surface other apps use to read stored review-analysis results. Nothing else here is imported across apps."""
from apps.review_analysis.models import ReviewSignal


def review_signals(review_ids):
    """{review id: [signal dicts]} from the newest analysis run that read each review. Reviews never analyzed are absent."""
    wanted = {int(r) for r in review_ids}
    out, run_of = {}, {}
    rows = ReviewSignal.objects.filter(review_id__in=wanted).order_by("-run__created_at", "pk").values(
        "review_id", "run_id", "topic", "target", "normalized_target", "sentiment", "stance", "occasion", "evidence")
    for row in rows:
        rid = row["review_id"]
        if run_of.setdefault(rid, row["run_id"]) != row["run_id"]:
            continue  # an older run's read of the same review
        out.setdefault(rid, []).append({k: row[k] for k in ("topic", "target", "normalized_target", "sentiment", "stance", "occasion", "evidence")})
    return out
