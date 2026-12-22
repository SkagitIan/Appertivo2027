"""Shared, provenance-aware market data.

Everything here is keyed by the real business (Google Place ID) or by URL, never by
organization, so one crawl or review pull serves every customer that needs it.
Analysis reads these tables; it never calls a provider.
"""
from django.conf import settings
from django.db import models


class Venue(models.Model):
    """One real business, shared across organizations."""
    google_place_id = models.CharField(max_length=255, unique=True)
    name = models.CharField(max_length=200)
    address = models.CharField(max_length=300, blank=True)
    city = models.CharField(max_length=120, blank=True)
    region = models.CharField(max_length=120, blank=True)
    country_code = models.CharField(max_length=2, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    website = models.URLField(max_length=500, blank=True)
    business_status = models.CharField(max_length=40, blank=True)
    primary_type = models.CharField(max_length=80, blank=True)
    places_normalized = models.JSONField(default=dict, blank=True)
    places_raw = models.JSONField(default=dict, blank=True)
    places_fields = models.JSONField(default=list, blank=True)
    places_has_details = models.BooleanField(default=False)
    places_fetched_at = models.DateTimeField(null=True, blank=True)
    places_expires_at = models.DateTimeField(null=True, blank=True)
    reviews_fetched_at = models.DateTimeField(null=True, blank=True)
    # PriceGap remembers a site-specific scrape block so it does not spend repeatedly on a venue
    # that Firecrawl explicitly refuses. This is separate from provider-wide outages.
    pricegap_site_failures = models.PositiveSmallIntegerField(default=0)
    pricegap_site_blocked = models.BooleanField(default=False)
    pricegap_site_block_reason = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Region(models.Model):
    """A city-level market shared by every customer located in it."""
    city = models.CharField(max_length=120)
    region = models.CharField(max_length=120, blank=True)
    country_code = models.CharField(max_length=2, blank=True)
    last_fetched_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["city", "region", "country_code"], name="unique_market_region")]

    def __str__(self):
        return ", ".join(part for part in (self.city, self.region) if part)


class SearchCell(models.Model):
    """One Google text-search walk (a query over one map cell, with its pages) kept so restaurants in the same area share it.
    Cells sit on a fixed world grid, so two restaurants a few miles apart read the same rows instead of paying for the search twice.
    Provider content: it expires with `PRICE_CHECK_CELL_CACHE_DAYS` and is removed by the nightly purge."""

    query = models.CharField(max_length=200)
    area = models.CharField(max_length=80)  # "south,west,north,east" of the cell
    places = models.JSONField(default=list)
    requests_used = models.PositiveSmallIntegerField(default=0)
    fetched_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["query", "area"], name="unique_search_cell")]

    def __str__(self):
        return f"{self.query} @ {self.area}"


class CompetitorSet(models.Model):
    """One competitor-discovery result for a subject venue."""
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        DISCOVERED = "discovered", "Discovered"
        RESOLVED = "resolved", "Resolved"
        FAILED = "failed", "Failed"

    subject = models.ForeignKey(Venue, on_delete=models.CASCADE, related_name="competitor_sets")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    provider = models.CharField(max_length=30, blank=True)
    model = models.CharField(max_length=100, blank=True)
    prompt_version = models.PositiveSmallIntegerField(default=1)
    search_summary = models.TextField(blank=True)
    raw_response = models.JSONField(default=dict, blank=True)
    ai_request = models.ForeignKey("ai_engine.AIRequest", null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class CompetitorEntry(models.Model):
    """One AI-named candidate and how it matched Google Places."""
    class Occasion(models.TextChoices):
        DIRECT = "direct", "Direct"
        DATE_NIGHT = "date_night", "Date night"
        DRINKS_SOCIAL = "drinks_social", "Drinks and social"
        FAMILY_CASUAL = "family_casual", "Family and casual"
        LOCAL_DRAW = "local_draw", "Local draw"

    class MatchStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        MATCHED = "matched", "Matched"
        NO_MATCH = "no_match", "No Places match"
        CLOSED = "closed", "Not operational"
        TOO_FAR = "too_far", "Too far away"
        IS_SUBJECT = "is_subject", "Is the subject"
        DUPLICATE = "duplicate", "Duplicate"
        WEBSITE_BLOCKED = "website_blocked", "Website blocked"
        NOT_NEEDED = "not_needed", "Not needed (limit reached)"
        ERROR = "error", "Lookup error"

    competitor_set = models.ForeignKey(CompetitorSet, on_delete=models.CASCADE, related_name="entries")
    rank = models.PositiveSmallIntegerField()
    ai_name = models.CharField(max_length=200)
    ai_address = models.CharField(max_length=300, blank=True)
    ai_website = models.URLField(max_length=500, blank=True)
    occasion = models.CharField(max_length=20, choices=Occasion.choices, default=Occasion.DIRECT)
    reason = models.TextField(blank=True)
    source_urls = models.JSONField(default=list, blank=True)
    match_status = models.CharField(max_length=20, choices=MatchStatus.choices, default=MatchStatus.PENDING)
    match_score = models.DecimalField(max_digits=4, decimal_places=3, null=True, blank=True)
    distance_meters = models.PositiveIntegerField(null=True, blank=True)
    match_note = models.CharField(max_length=300, blank=True)
    venue = models.ForeignKey(Venue, null=True, blank=True, on_delete=models.SET_NULL, related_name="competitor_entries")

    class Meta:
        ordering = ["competitor_set", "rank"]


class VenueReview(models.Model):
    venue = models.ForeignKey(Venue, on_delete=models.CASCADE, related_name="reviews")
    provider = models.CharField(max_length=40, default="outscraper")
    external_id = models.CharField(max_length=255)
    rating = models.DecimalField(max_digits=3, decimal_places=1, null=True, blank=True)
    text = models.TextField(blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    source_url = models.URLField(max_length=1000, blank=True)
    owner_response = models.TextField(blank=True)
    raw = models.JSONField(default=dict, blank=True)
    retrieved_at = models.DateTimeField(auto_now_add=True)
    content_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ["-published_at"]
        constraints = [models.UniqueConstraint(fields=["venue", "provider", "external_id"], name="unique_venue_review")]


class CrawlSnapshot(models.Model):
    class Status(models.TextChoices):
        STARTED = "started", "Started"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    venue = models.ForeignKey(Venue, on_delete=models.CASCADE, related_name="crawls")
    start_url = models.URLField(max_length=500)
    remote_job_id = models.CharField(max_length=120, blank=True, db_index=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.STARTED)
    page_limit = models.PositiveIntegerField(null=True, blank=True)
    page_count = models.PositiveIntegerField(default=0)
    credits_used = models.PositiveIntegerField(null=True, blank=True)
    failed_urls = models.JSONField(default=list, blank=True)
    robots_blocked = models.JSONField(default=list, blank=True)
    error = models.CharField(max_length=500, blank=True)
    integration_request = models.ForeignKey("integrations.IntegrationRequest", null=True, blank=True, on_delete=models.SET_NULL)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]


class WebPage(models.Model):
    class Kind(models.TextChoices):
        HOME = "home", "Home"
        MENU = "menu", "Menu"
        ABOUT = "about", "About"
        CATERING = "catering", "Catering"
        EVENTS = "events", "Events"
        OTHER = "other", "Other"

    venue = models.ForeignKey(Venue, on_delete=models.CASCADE, related_name="pages")
    snapshot = models.ForeignKey(CrawlSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name="pages")
    url = models.URLField(max_length=1000)
    url_hash = models.CharField(max_length=64)
    content_hash = models.CharField(max_length=64)
    title = models.CharField(max_length=500, blank=True)
    markdown = models.TextField(blank=True)
    status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.OTHER)
    links = models.JSONField(default=list, blank=True)  # every link on the page, footer included
    fetched_at = models.DateTimeField()

    class Meta:
        ordering = ["venue", "url"]
        constraints = [models.UniqueConstraint(fields=["venue", "url_hash"], name="unique_venue_page")]


class WebsiteEmail(models.Model):
    """Every syntactically valid public email address found on a venue website.

    We keep the page and discovery method so outreach can show provenance and so
    a later scrape can add new addresses without replacing the earlier evidence.
    ``usable`` is deliberately separate from existence: addresses such as
    noreply@sentry.io are still referenced by the site, but should not become a
    prospect's default contact address.
    """

    venue = models.ForeignKey(Venue, on_delete=models.CASCADE, related_name="website_emails")
    page = models.ForeignKey(WebPage, null=True, blank=True, on_delete=models.SET_NULL, related_name="email_addresses")
    address = models.CharField(max_length=254)
    source_url = models.URLField(max_length=1000)
    source_kind = models.CharField(max_length=20, default="page_text")  # page_text or mailto
    usable = models.BooleanField(default=True)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["venue", "address", "source_url"]
        constraints = [models.UniqueConstraint(
            fields=["venue", "address", "source_url", "source_kind"],
            name="unique_venue_website_email_source",
        )]

    def __str__(self):
        return f"{self.address} · {self.venue}"


class MenuAsset(models.Model):
    """A menu image found on a crawled page. Bytes are not stored, only the hash."""
    class Status(models.TextChoices):
        OK = "ok", "OK"
        INVALID = "invalid", "Not a supported image"
        TOO_LARGE = "too_large", "Too large"
        DOWNLOAD_FAILED = "download_failed", "Download failed"

    venue = models.ForeignKey(Venue, on_delete=models.CASCADE, related_name="menu_assets")
    page = models.ForeignKey(WebPage, null=True, blank=True, on_delete=models.SET_NULL, related_name="assets")
    source_url = models.URLField(max_length=1000)
    url_hash = models.CharField(max_length=64)
    sha256 = models.CharField(max_length=64, blank=True)
    content_type = models.CharField(max_length=80, blank=True)
    byte_size = models.PositiveIntegerField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices)
    error = models.CharField(max_length=300, blank=True)
    checked_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["venue", "url_hash"], name="unique_venue_menu_asset")]


class ExtractedMenu(models.Model):
    class Status(models.TextChoices):
        COMPLETE = "complete", "Complete"
        PARTIAL = "partial", "Partial"
        NOT_FOUND = "not_found", "No menu found"
        FAILED = "failed", "Failed"

    venue = models.ForeignKey(Venue, on_delete=models.CASCADE, related_name="menus")
    input_hash = models.CharField(max_length=64, db_index=True)
    provider = models.CharField(max_length=30, blank=True)
    model = models.CharField(max_length=100, blank=True)
    prompt_version = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=20, choices=Status.choices)
    pages_used = models.JSONField(default=list, blank=True)
    images_used = models.JSONField(default=list, blank=True)
    coverage_notes = models.JSONField(default=list, blank=True)
    ai_requests = models.JSONField(default=list, blank=True)
    extracted_at = models.DateTimeField(auto_now_add=True)
    tags_version = models.PositiveSmallIntegerField(default=0)  # 0 = dishes not tagged yet (services/menu_tags.py)
    tags_request_id = models.CharField(max_length=64, blank=True)
    tagged_at = models.DateTimeField(null=True, blank=True)
    origin = models.CharField(max_length=10, default="website")  # "owner" = read from a file the owner uploaded; wins over website menus

    class Meta:
        ordering = ["-extracted_at"]

    @classmethod
    def current_for(cls, venue, *, usable_only=False):
        """The menu to analyze: the owner's own upload if there is a usable one, else the newest website menu."""
        usable = [cls.Status.COMPLETE, cls.Status.PARTIAL]
        owner = cls.objects.filter(venue=venue, origin="owner", status__in=usable).first()
        if owner:
            return owner
        query = cls.objects.filter(venue=venue)
        return (query.filter(status__in=usable) if usable_only else query).first()


class MenuItem(models.Model):
    menu = models.ForeignKey(ExtractedMenu, on_delete=models.CASCADE, related_name="items")
    name = models.CharField(max_length=300)
    category = models.CharField(max_length=200, blank=True)
    description = models.TextField(blank=True)
    price_text = models.CharField(max_length=120, blank=True)
    price_min = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    price_max = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    price_options = models.JSONField(default=list, blank=True)  # explicitly labelled portions or variants from the displayed menu
    variants = models.JSONField(default=list, blank=True)
    included_items = models.JSONField(default=list, blank=True)
    ingredients_explicit = models.JSONField(default=list, blank=True)
    ingredients_inferred = models.JSONField(default=list, blank=True)
    source_kind = models.CharField(max_length=10, default="text")
    source_url = models.URLField(max_length=1000, blank=True)
    evidence_excerpt = models.TextField(blank=True)
    tags = models.JSONField(default=list, blank=True)  # AI-assigned dining-trend tags, from menu_tags.TAGS

    class Meta:
        ordering = ["menu", "category", "name"]


class SearchResult(models.Model):
    """One organic search result. Venue results describe a business; region results a market."""
    venue = models.ForeignKey(Venue, null=True, blank=True, on_delete=models.CASCADE, related_name="search_results")
    region = models.ForeignKey(Region, null=True, blank=True, on_delete=models.CASCADE, related_name="search_results")
    query = models.CharField(max_length=300)
    engine = models.CharField(max_length=40)
    position = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=500, blank=True)
    link = models.URLField(max_length=1000, blank=True)
    snippet = models.TextField(blank=True)
    source = models.CharField(max_length=200, blank=True)
    published_text = models.CharField(max_length=120, blank=True)
    raw = models.JSONField(default=dict, blank=True)
    fetched_at = models.DateTimeField()
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["query", "position"]


class PlatformListing(models.Model):
    """A venue's page on Yelp or Tripadvisor, found through Outscraper. No longer collected; earlier rows are kept."""
    class Platform(models.TextChoices):
        YELP = "yelp", "Yelp"
        TRIPADVISOR = "tripadvisor", "Tripadvisor"

    class Status(models.TextChoices):
        FOUND = "found", "Found"
        NOT_FOUND = "not_found", "Not found"

    venue = models.ForeignKey(Venue, on_delete=models.CASCADE, related_name="platform_listings")
    platform = models.CharField(max_length=20, choices=Platform.choices)
    status = models.CharField(max_length=20, choices=Status.choices)
    url = models.URLField(max_length=1000, blank=True)
    found_via = models.CharField(max_length=40, blank=True)  # saved search result, outscraper search, serpapi search
    listed_name = models.CharField(max_length=300, blank=True)
    rating = models.DecimalField(max_digits=3, decimal_places=1, null=True, blank=True)
    review_count = models.PositiveIntegerField(null=True, blank=True)
    ranking_text = models.CharField(max_length=300, blank=True)  # e.g. Tripadvisor "#7 of 85 restaurants in ..."
    note = models.CharField(max_length=300, blank=True)
    raw = models.JSONField(default=dict, blank=True)  # business-level fields as returned, reviews removed
    fetched_at = models.DateTimeField()
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["venue", "platform"]
        constraints = [models.UniqueConstraint(fields=["venue", "platform"], name="unique_venue_platform_listing")]

    def __str__(self):
        return f"{self.venue} on {self.get_platform_display()}"


class SocialProfile(models.Model):
    """A social media profile link for a venue. Presence only; no follower counts."""
    class Platform(models.TextChoices):
        INSTAGRAM = "instagram", "Instagram"
        FACEBOOK = "facebook", "Facebook"
        TIKTOK = "tiktok", "TikTok"
        X = "x", "X / Twitter"
        YOUTUBE = "youtube", "YouTube"

    class Source(models.TextChoices):
        WEBSITE = "website", "Restaurant's own website"
        SEARCH = "search", "Google results for the name"

    venue = models.ForeignKey(Venue, on_delete=models.CASCADE, related_name="social_profiles")
    platform = models.CharField(max_length=20, choices=Platform.choices)
    handle = models.CharField(max_length=200)
    url = models.URLField(max_length=1000)
    source = models.CharField(max_length=20, choices=Source.choices)
    found_url = models.URLField(max_length=1000, blank=True)  # the page or search result it was found on
    found_at = models.DateTimeField()

    class Meta:
        ordering = ["venue", "platform", "handle"]
        constraints = [models.UniqueConstraint(fields=["venue", "platform", "handle"], name="unique_venue_social_profile")]


class RegionalProfile(models.Model):
    """A sourced culinary profile of a town and its trade area, from one grounded web-search call.

    Data collection, not analysis: it describes the area and never reads our competitor data.
    """
    region = models.ForeignKey(Region, on_delete=models.CASCADE, related_name="profiles")
    anchor_venue = models.ForeignKey(Venue, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    provider = models.CharField(max_length=30, blank=True)
    model = models.CharField(max_length=100, blank=True)
    prompt_version = models.PositiveSmallIntegerField(default=1)
    area_summary = models.TextField(blank=True)
    trade_area = models.JSONField(default=list, blank=True)
    raw_response = models.JSONField(default=dict, blank=True)
    ai_request = models.ForeignKey("ai_engine.AIRequest", null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Culinary profile: {self.region}"


class FoodTrendProfile(models.Model):
    """What is trending in restaurant food and drink across the US right now, from one grounded web-search call a month.

    Shared by every restaurant (not tied to a town). Each finding keeps its source links; findings without sources are marked inferred.
    Data collection only: tools read it, and it never sees any customer's data.
    """
    scope = models.CharField(max_length=20, default="national")
    period = models.CharField(max_length=7, help_text="YYYY-MM the research was done for")
    prompt_version = models.PositiveSmallIntegerField(default=1)
    summary = models.TextField(blank=True)
    findings = models.JSONField(default=list, blank=True)  # [{label, kind, detail, why_it_works, match_terms, momentum, source_urls, basis}]
    raw_response = models.JSONField(default=dict, blank=True)
    provider = models.CharField(max_length=30, blank=True)
    model = models.CharField(max_length=100, blank=True)
    ai_request = models.ForeignKey("ai_engine.AIRequest", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Food trends {self.scope} {self.period}"


class RegionalFinding(models.Model):
    class Section(models.TextChoices):
        IDENTITY = "identity", "What the area is known for"
        LOCAL_INGREDIENT = "local_ingredient", "Local ingredient or product"
        LOCAL_FAVORITE = "local_favorite", "Local favorite"
        CULINARY_STYLE = "culinary_style", "Culinary style"
        DINING_VIBE = "dining_vibe", "Dining vibe"
        UNMET_DEMAND = "unmet_demand", "Unmet demand"
        SEASONAL = "seasonal", "Seasonal driver"
        RECENT_CHANGE = "recent_change", "Recent change"
        LOCAL_INTEREST = "local_interest", "Local interest (what diners look for)"

    class Basis(models.TextChoices):
        SOURCED = "sourced", "Found in sources"
        INFERRED = "inferred", "Model inference (unverified)"

    profile = models.ForeignKey(RegionalProfile, on_delete=models.CASCADE, related_name="findings")
    position = models.PositiveSmallIntegerField()
    section = models.CharField(max_length=30, choices=Section.choices)
    title = models.CharField(max_length=300)
    detail = models.TextField(blank=True)
    dishes = models.JSONField(default=list, blank=True)  # dishes, drinks or ingredients named, lower case
    venues_named = models.JSONField(default=list, blank=True)
    months = models.JSONField(default=list, blank=True)  # 1-12 when the finding is seasonal
    evidence_date = models.CharField(max_length=60, blank=True)
    source_urls = models.JSONField(default=list, blank=True)
    basis = models.CharField(max_length=20, choices=Basis.choices)
    kind = models.CharField(max_length=20, blank=True)  # local_interest only: dish, ingredient, style or trend

    class Meta:
        ordering = ["profile", "section", "position"]


class AcquisitionRun(models.Model):
    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        COMPLETE = "complete", "Complete"
        PARTIAL = "partial", "Partial (some data missing)"
        BLOCKED = "blocked", "Blocked"
        FAILED = "failed", "Failed"

    organization = models.ForeignKey("accounts.Organization", on_delete=models.CASCADE, related_name="acquisition_runs")
    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="acquisition_runs")
    subject = models.ForeignKey(Venue, on_delete=models.PROTECT, related_name="subject_runs")
    competitor_set = models.ForeignKey(CompetitorSet, null=True, blank=True, on_delete=models.SET_NULL, related_name="runs")
    initiated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    class Kind(models.TextChoices):
        FULL = "full", "Competitive analysis"
        REGION = "region", "Local research only"
        PREP = "prep", "Menu prep (at signup)"
        PRICE = "price", "Menu price check"

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.RUNNING)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.FULL)
    # Owner-started runs pause after competitor resolution until the owner confirms the list.
    owner_review = models.BooleanField(default=False)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    notified_at = models.DateTimeField(null=True, blank=True)
    list_ready_notified_at = models.DateTimeField(null=True, blank=True)  # "check your competitor list" email sent
    list_reminded_at = models.DateTimeField(null=True, blank=True)  # one reminder if the list is still unchecked
    # After collection: "" (not started), queued, matching, menu_ai, reviews, synthesis, done. report_note keeps skips and stops.
    report_stage = models.CharField(max_length=20, blank=True)  # also "needs_menu": waiting for the owner's menu upload (or "continue without")
    report_note = models.TextField(blank=True)
    report_stage_at = models.DateTimeField(null=True, blank=True)
    owner_viewed_at = models.DateTimeField(null=True, blank=True)  # first time the owner opened the finished report
    force_refresh = models.BooleanField(default=False)
    # Weekly monitoring: fetch websites again with the free fetch only (Firecrawl just for places with no menu yet); menus are re-read only when their pages changed.
    recrawl = models.BooleanField(default=False)
    blocked_reason = models.CharField(max_length=500, blank=True)
    blocked_providers = models.JSONField(default=list, blank=True)
    budget_usd = models.DecimalField(max_digits=10, decimal_places=4, null=True, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"Acquisition {self.pk} for {self.subject}"

    @property
    def awaiting_review(self):
        return self.owner_review and self.confirmed_at is None


class AcquisitionTask(models.Model):
    """One unit of work. Drives the job queue and the progress view."""
    class Kind(models.TextChoices):
        DISCOVER = "discover", "Competitor discovery"
        RESOLVE = "resolve", "Competitor resolution"
        DETAILS = "details", "Place details"
        REVIEWS = "reviews", "Reviews"
        CRAWL = "crawl", "Website crawl"
        MENU = "menu", "Menu extraction"
        SEARCH = "search", "Business search results"
        REGION = "region", "Region search results"
        REGION_PROFILE = "region_profile", "Regional culinary profile"
        YELP = "yelp", "Yelp listing and reviews"
        TRIPADVISOR = "tripadvisor", "Tripadvisor listing and reviews"

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        WAITING = "waiting", "Waiting on provider"
        SUCCEEDED = "succeeded", "Succeeded"
        CACHED = "cached", "Reused cached data"
        SKIPPED = "skipped", "Skipped"
        FAILED = "failed", "Failed"
        BLOCKED = "blocked", "Blocked"

    TERMINAL = {Status.SUCCEEDED, Status.CACHED, Status.SKIPPED, Status.FAILED, Status.BLOCKED}

    run = models.ForeignKey(AcquisitionRun, on_delete=models.CASCADE, related_name="tasks")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    venue = models.ForeignKey(Venue, null=True, blank=True, on_delete=models.CASCADE, related_name="tasks")
    region = models.ForeignKey(Region, null=True, blank=True, on_delete=models.CASCADE, related_name="tasks")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.QUEUED)
    priority = models.PositiveSmallIntegerField(default=100)
    attempts = models.PositiveSmallIntegerField(default=0)
    remote_job_id = models.CharField(max_length=200, blank=True, db_index=True)
    remote_started_at = models.DateTimeField(null=True, blank=True)
    next_check_at = models.DateTimeField(null=True, blank=True)
    detail = models.CharField(max_length=300, blank=True)
    error = models.CharField(max_length=1000, blank=True)
    estimated_cost_usd = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True)
    cost_unknown = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["run", "priority", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["run", "kind", "venue"], name="unique_run_task_per_venue"),
        ]

    @property
    def is_terminal(self):
        return self.status in self.TERMINAL

    def __str__(self):
        return f"{self.get_kind_display()} ({self.venue or self.region or 'run'})"


class CompetitorChoice(models.Model):
    """An owner's lasting choice about one competitor: always leave it out, or always include it."""
    class Choice(models.TextChoices):
        EXCLUDE = "exclude", "Leave out"
        INCLUDE = "include", "Added by owner"

    restaurant = models.ForeignKey("restaurants.Restaurant", on_delete=models.CASCADE, related_name="competitor_choices")
    venue = models.ForeignKey(Venue, on_delete=models.CASCADE, related_name="owner_choices")
    choice = models.CharField(max_length=10, choices=Choice.choices)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["restaurant", "venue"], name="one_choice_per_restaurant_venue")]

    def __str__(self):
        return f"{self.get_choice_display()}: {self.venue} for {self.restaurant}"


class MenuUpload(models.Model):
    """A menu file the owner uploaded for an analysis. The bytes are kept only until the file has been read, then cleared (hash stays)."""
    class Status(models.TextChoices):
        PENDING = "pending", "Waiting to be read"
        PROCESSED = "processed", "Read"
        FAILED = "failed", "Could not be read"

    run = models.ForeignKey(AcquisitionRun, on_delete=models.CASCADE, related_name="menu_uploads")
    venue = models.ForeignKey(Venue, on_delete=models.CASCADE, related_name="menu_uploads")
    original_name = models.CharField(max_length=200)
    kind = models.CharField(max_length=10)  # pdf, image, text
    content_type = models.CharField(max_length=80, blank=True)
    byte_size = models.PositiveIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True)
    data = models.BinaryField(blank=True, default=b"")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    error = models.CharField(max_length=300, blank=True)
    batch = models.PositiveSmallIntegerField(default=1)  # one batch per submit; the number of batches per run is capped
    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at"]
