"""Which competitors have anything to analyze. A venue whose reviews were collected and that holds no review with text is not a useful competitor."""
from apps.market_data.models import VenueReview


def with_text_reviews(venues):
    """Keep venues that have at least one stored review with text, or whose reviews were never collected yet (unknown, not empty)."""
    venues = list(venues)
    have = set(VenueReview.objects.filter(venue__in=venues).exclude(text="").values_list("venue_id", flat=True))
    return [v for v in venues if v.pk in have or v.reviews_fetched_at is None]
