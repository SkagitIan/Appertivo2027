"""Django settings for the Appertivo platform foundation."""
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

def load_local_environment(path):
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)

load_local_environment(BASE_DIR / ".env")

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "local-development-only-change-before-deploy")
DEBUG = os.getenv("DJANGO_DEBUG", "true").lower() == "true"
if not DEBUG and SECRET_KEY == "local-development-only-change-before-deploy":
    raise RuntimeError("Set DJANGO_SECRET_KEY before disabling DEBUG.")
ALLOWED_HOSTS = [host.strip() for host in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if host.strip()]

INSTALLED_APPS = [
    "apps.admin_dashboard.apps.AppertivoAdminConfig", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles", "django.contrib.humanize",
    "apps.accounts.apps.AccountsConfig", "apps.restaurants.apps.RestaurantsConfig",
    "apps.integrations.apps.IntegrationsConfig", "apps.ai_engine.apps.AiEngineConfig",
    "apps.context_tools.apps.ContextToolsConfig", "apps.activity.apps.ActivityConfig",
    "apps.documents.apps.DocumentsConfig", "apps.admin_dashboard.apps.AdminDashboardConfig",
    "apps.competitive_analysis.apps.CompetitiveAnalysisConfig",
    "apps.workspace.apps.WorkspaceConfig", "apps.ops_console.apps.OpsConsoleConfig",
    "apps.seo.apps.SeoConfig", "apps.resources.apps.ResourcesConfig", "apps.free_tools.apps.FreeToolsConfig",
    "apps.market_data.apps.MarketDataConfig", "apps.review_analysis.apps.ReviewAnalysisConfig", "apps.menu_analysis.apps.MenuAnalysisConfig", "apps.market_synthesis.apps.MarketSynthesisConfig", "apps.prompt_lab.apps.PromptLabConfig", "apps.delivery_builder.apps.DeliveryBuilderConfig", "apps.price_check.apps.PriceCheckConfig", "apps.billing.apps.BillingConfig", "apps.monitoring.apps.MonitoringConfig", "apps.prospects.apps.ProspectsConfig", "apps.social_content.apps.SocialContentConfig", "apps.staff_console.apps.StaffConsoleConfig",
    "apps.menu_acquisition.apps.MenuAcquisitionConfig", "apps.delivery_menu.apps.DeliveryMenuConfig", "apps.specials.apps.SpecialsConfig",
    "procrastinate.contrib.django",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.seo.middleware.NoIndexNonProductionMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.workspace.preview.StaffPreviewMiddleware",
    "apps.activity.sentry_user.SentryUserMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request", "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages", "apps.seo.context.site", "apps.workspace.staff_tools.staff_bar",
    ]},
}]
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASES = {"default": {
    "ENGINE": "django.db.backends.postgresql",
    "NAME": os.getenv("POSTGRES_DB", "appertivo2027"),
    "USER": os.getenv("POSTGRES_USER", "appertivo"),
    "PASSWORD": os.getenv("POSTGRES_PASSWORD", ""),
    "HOST": os.getenv("POSTGRES_HOST", "127.0.0.1"),
    "PORT": os.getenv("POSTGRES_PORT", "5432"),
    "CONN_MAX_AGE": int(os.getenv("POSTGRES_CONN_MAX_AGE", "60")),
}}

AUTH_USER_MODEL = "accounts.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LANGUAGE_CODE = "en-us"
TIME_ZONE = "America/Los_Angeles"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}

# Hosting behind an HTTPS proxy (e.g. Railway). Values come from the environment only.
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.getenv("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]
if os.getenv("DJANGO_BEHIND_HTTPS_PROXY", "false").lower() == "true":
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = int(os.getenv("DJANGO_HSTS_SECONDS", "3600"))  # raise to a year once HTTPS is settled
    SECURE_CONTENT_TYPE_NOSNIFF = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "app-overview"
LOGOUT_REDIRECT_URL = "home"

APPERTIVO_INTERNAL_TOOL_MODE = os.getenv("APPERTIVO_INTERNAL_TOOL_MODE", "true" if DEBUG else "false").lower() == "true"

AI_PROVIDER_SETTINGS = {
    "openai": {"enabled": os.getenv("OPENAI_ENABLED", "true").lower() == "true", "api_key": os.getenv("OPENAI_API_KEY", ""), "default_model": os.getenv("OPENAI_DEFAULT_MODEL") or ("gpt-6-luna" if APPERTIVO_INTERNAL_TOOL_MODE else ""), "base_url": os.getenv("OPENAI_API_BASE_URL", "https://api.openai.com/v1"), "timeout": int(os.getenv("OPENAI_TIMEOUT", "45")), "max_retries": int(os.getenv("OPENAI_MAX_RETRIES", "2"))},
    "gemini": {"enabled": os.getenv("GEMINI_ENABLED", "true").lower() == "true", "api_key": os.getenv("GEMINI_API_KEY", ""), "default_model": os.getenv("GEMINI_DEFAULT_MODEL") or ("gemini-3.8-flash" if APPERTIVO_INTERNAL_TOOL_MODE else ""), "base_url": os.getenv("GEMINI_API_BASE_URL", "https://generativelanguage.googleapis.com/v1beta"), "timeout": int(os.getenv("GEMINI_TIMEOUT", "60")), "max_retries": int(os.getenv("GEMINI_MAX_RETRIES", "2"))},
}
AI_ROUTING_DEFAULTS = {
    "large_context": os.getenv("AI_LARGE_CONTEXT_PROVIDER", "gemini"),
    "low_cost": os.getenv("AI_LOW_COST_PROVIDER", "gemini"),
    "fast_precise": os.getenv("AI_FAST_PRECISE_PROVIDER", "openai"),
    "structured": os.getenv("AI_STRUCTURED_PROVIDER", "openai"),
}
AI_COST_PER_MILLION_TOKENS = {
    "openai": {"input": os.getenv("OPENAI_INPUT_COST_PER_MILLION", ""), "output": os.getenv("OPENAI_OUTPUT_COST_PER_MILLION", "")},
    "gemini": {"input": os.getenv("GEMINI_INPUT_COST_PER_MILLION", ""), "output": os.getenv("GEMINI_OUTPUT_COST_PER_MILLION", "")},
}
# Rates for a specific model win over the provider-level rates above. gpt-6-luna: $0.10 input / $0.50 output per million tokens (product owner, 2026-12-10).
AI_COST_PER_MILLION_TOKENS_BY_MODEL = {"gpt-6-luna": {"input": "0.1", "output": "0.5"}}
# OpenAI web search tool calls carry a per-call fee on top of tokens. Blank means "unknown".
OPENAI_IMAGE_COST_USD = os.getenv("OPENAI_IMAGE_COST_USD", "")  # per generated image; blank = cost shown as unknown
OPENAI_WEB_SEARCH_COST_PER_CALL_USD = os.getenv("OPENAI_WEB_SEARCH_COST_PER_CALL_USD", "")
PLACES_API_KEY = os.getenv("GOOGLE_PLACES_API_KEY") or os.getenv("GOOGLE_MAPS_API_KEY") or os.getenv("GOOGLE_API_KEY", "")
PLACES_API_BASE_URL = os.getenv("PLACES_API_BASE_URL", "https://places.googleapis.com/v1")
PLACES_STORE_RAW_RESPONSES = os.getenv("PLACES_STORE_RAW_RESPONSES", "true" if APPERTIVO_INTERNAL_TOOL_MODE else "false").lower() == "true"
# Autocomplete returns prediction fields, not Place fields. Keep this mask small for the selector.
PLACES_AUTOCOMPLETE_FIELDS = os.getenv("PLACES_AUTOCOMPLETE_FIELDS", "suggestions.placePrediction.placeId,suggestions.placePrediction.text.text,suggestions.placePrediction.structuredFormat")
# Text Search is used for candidate discovery. The legacy mask keeps the original qualification signals;
# adaptive discovery uses the cheaper identity/location/status mask and fetches website data in Details.
PLACES_TEXT_SEARCH_FIELDS = os.getenv("PLACES_TEXT_SEARCH_FIELDS", "places.id,places.displayName,places.formattedAddress,places.shortFormattedAddress,places.location,places.primaryType,places.primaryTypeDisplayName,places.types,places.businessStatus,places.googleMapsUri,places.websiteUri,places.priceLevel,places.rating,places.userRatingCount")
PLACES_TEXT_SEARCH_DISCOVERY_FIELDS = os.getenv("PLACES_TEXT_SEARCH_DISCOVERY_FIELDS", "places.id,places.displayName,places.formattedAddress,places.location,places.primaryType,places.businessStatus")
# Place Details is the authoritative subject/competitor snapshot. Reviews are intentionally excluded because Outscraper is the review source.
PLACES_DETAILS_FIELDS = os.getenv("PLACES_DETAILS_FIELDS", "id,name,displayName,formattedAddress,shortFormattedAddress,addressComponents,postalAddress,location,viewport,plusCode,types,primaryType,primaryTypeDisplayName,businessStatus,googleMapsUri,googleMapsLinks,websiteUri,nationalPhoneNumber,internationalPhoneNumber,openingDate,timeZone,utcOffsetMinutes,regularOpeningHours,regularSecondaryOpeningHours,currentOpeningHours,currentSecondaryOpeningHours,priceLevel,priceRange,rating,userRatingCount,dineIn,takeout,delivery,reservable,outdoorSeating,parkingOptions,paymentOptions,accessibilityOptions,servesBeer,servesWine,servesCocktails,servesCoffee,servesBreakfast,servesBrunch,servesLunch,servesDinner,servesDessert,servesVegetarianFood,goodForChildren,goodForGroups,goodForWatchingSports,liveMusic,allowsDogs,menuForChildren,pureServiceAreaBusiness,editorialSummary")
PLACES_PRICE_CHECK_DETAILS_FIELDS = os.getenv("PLACES_PRICE_CHECK_DETAILS_FIELDS", "id,name,displayName,formattedAddress,location,primaryType,businessStatus,websiteUri")
# Serve a stored Place Details snapshot for as long as the retention policy allows (30 days) so repeat
# lookups of the same place_id never trigger another paid call. Cache expiry is capped at retention expiry.
PLACES_CACHE_SECONDS = int(os.getenv("PLACES_CACHE_SECONDS", str(30 * 24 * 3600)))
# Autocomplete requests allowed per onboarding session (bounds cost from one visitor).
PLACES_ESTIMATED_COST_USD = os.getenv("PLACES_ESTIMATED_COST_USD", "")
PLACES_DETAILS_ESTIMATED_COST_USD = os.getenv("PLACES_DETAILS_ESTIMATED_COST_USD", PLACES_ESTIMATED_COST_USD)
PLACES_TEXT_SEARCH_ESTIMATED_COST_USD = os.getenv("PLACES_TEXT_SEARCH_ESTIMATED_COST_USD", PLACES_ESTIMATED_COST_USD)
PLACES_AUTOCOMPLETE_ESTIMATED_COST_USD = os.getenv("PLACES_AUTOCOMPLETE_ESTIMATED_COST_USD", PLACES_ESTIMATED_COST_USD)
OUTSCRAPER_API_KEY = os.getenv("OUTSCRAPER_API_KEY", "")
OUTSCRAPER_SUBMIT_TIMEOUT = int(os.getenv("OUTSCRAPER_SUBMIT_TIMEOUT", "30"))  # async submit and result reads only
OUTSCRAPER_BASE_URL = os.getenv("OUTSCRAPER_BASE_URL", "https://api.outscraper.com")
OUTSCRAPER_TIMEOUT = int(os.getenv("OUTSCRAPER_TIMEOUT", "90"))
OUTSCRAPER_CACHE_SECONDS = int(os.getenv("OUTSCRAPER_CACHE_SECONDS", "21600"))
OUTSCRAPER_ESTIMATED_COST_USD = os.getenv("OUTSCRAPER_ESTIMATED_COST_USD", "")
OUTSCRAPER_STORE_RAW_RESPONSES = os.getenv("OUTSCRAPER_STORE_RAW_RESPONSES", "false").lower() == "true"
AI_MAX_INPUT_CHARS = int(os.getenv("AI_MAX_INPUT_CHARS", "1000000"))
AI_MAX_OUTPUT_TOKENS = int(os.getenv("AI_MAX_OUTPUT_TOKENS", "4096"))
REVIEW_EXTRACTION_MAX_OUTPUT_TOKENS = int(os.getenv("REVIEW_EXTRACTION_MAX_OUTPUT_TOKENS", "16000"))
REVIEW_EXTRACTION_BATCH_SIZE = int(os.getenv("REVIEW_EXTRACTION_BATCH_SIZE", "15"))
REVIEW_CHANGE_MIN_REVIEWS_PER_HALF = int(os.getenv("REVIEW_CHANGE_MIN_REVIEWS_PER_HALF", "8"))
REVIEW_CHANGE_MIN_RATE_SHIFT = float(os.getenv("REVIEW_CHANGE_MIN_RATE_SHIFT", "0.10"))
REVIEW_CHANGE_MIN_MENTIONS = int(os.getenv("REVIEW_CHANGE_MIN_MENTIONS", "3"))
REVIEW_RECURRING_MIN_RESTAURANTS = int(os.getenv("REVIEW_RECURRING_MIN_RESTAURANTS", "3"))
REVIEW_EARLY_SIGNAL_MIN_RESTAURANTS = int(os.getenv("REVIEW_EARLY_SIGNAL_MIN_RESTAURANTS", "2"))
REVIEW_MARKET_MIN_REVIEWS = int(os.getenv("REVIEW_MARKET_MIN_REVIEWS", "2"))
REVIEW_MARKET_MAX_FACTS = int(os.getenv("REVIEW_MARKET_MAX_FACTS", "40"))
REVIEW_ANALYSIS_MAX_AI_CALLS = int(os.getenv("REVIEW_ANALYSIS_MAX_AI_CALLS", "60"))
MENU_ANALYSIS_MAX_AI_CALLS = int(os.getenv("MENU_ANALYSIS_MAX_AI_CALLS", "20"))
MENU_ANALYSIS_BATCH_SIZE = int(os.getenv("MENU_ANALYSIS_BATCH_SIZE", "40"))
MENU_ANALYSIS_MAX_OUTPUT_TOKENS = int(os.getenv("MENU_ANALYSIS_MAX_OUTPUT_TOKENS", "16000"))
MENU_ANALYSIS_DISPATCH = os.getenv("MENU_ANALYSIS_DISPATCH", "queue")
MENU_ANALYSIS_PROVIDER = os.getenv("MENU_ANALYSIS_PROVIDER", "openai")
# Full-context market synthesis (experiment): the whole market's data in one capped call. Blank model = the provider's configured default.
MARKET_SYNTHESIS = {
    "PROVIDER": os.getenv("MARKET_SYNTHESIS_PROVIDER", "openai"),
    "MODEL": os.getenv("MARKET_SYNTHESIS_MODEL", ""),
    "COMPARE_PROVIDER": os.getenv("MARKET_SYNTHESIS_COMPARE_PROVIDER", "gemini"),  # second model for side-by-side tests (staff bar)
    "COMPARE_MAX_OUTPUT_TOKENS": int(os.getenv("MARKET_SYNTHESIS_COMPARE_MAX_OUTPUT_TOKENS", "48000")),  # Gemini counts its own reasoning against the output limit, so it needs more room
    "COMPARE_MODEL": os.getenv("MARKET_SYNTHESIS_COMPARE_MODEL", ""),  # blank = that provider's default model
    "MAX_INPUT_TOKENS": int(os.getenv("MARKET_SYNTHESIS_MAX_INPUT_TOKENS", "250000")),
    "MAX_OUTPUT_TOKENS": int(os.getenv("MARKET_SYNTHESIS_MAX_OUTPUT_TOKENS", "16000")),
    "TIMEOUT": int(os.getenv("MARKET_SYNTHESIS_TIMEOUT", "900")),
    "REVIEW_MAX_CHARS": int(os.getenv("MARKET_SYNTHESIS_REVIEW_MAX_CHARS", "1500")),
    "MAX_INGREDIENT_ROWS": int(os.getenv("MARKET_SYNTHESIS_MAX_INGREDIENT_ROWS", "60")),
    "DISPATCH": os.getenv("MARKET_SYNTHESIS_DISPATCH", "queue"),  # "inline" only in tests
}
# After an owner's competitor data is collected, one background job matches menus, runs review analysis and the
# full-context synthesis (the "What stood out" cards), then emails the owner. Each step keeps its own cap; this
# adds one ceiling on planned AI calls across the whole chain. Set REPORT_CHAIN_ENABLED=false to turn it off.
# Stored provider responses (IntegrationRequest.raw_response): on by default, bounded in size, kept PROVIDER_RAW_RETENTION_DAYS.
PROVIDER_RAW_STORE = os.environ.get("PROVIDER_RAW_STORE", "true").lower() == "true"
PROVIDER_RAW_MAX_BYTES = int(os.environ.get("PROVIDER_RAW_MAX_BYTES", "300000"))
PROVIDER_RAW_RETENTION_DAYS = int(os.environ.get("PROVIDER_RAW_RETENTION_DAYS", "30"))

# Bearer token for the read-only /ops/query/ endpoint (staff tooling). Blank turns the endpoint off (404).
OPS_TOKEN = os.environ.get("OPS_TOKEN", "")

# Generate Specials: one short AI call per new ask, capped per organization per rolling day.
SPECIALS = {
    "MAX_PER_WEEK": int(os.getenv("SPECIALS_MAX_PER_WEEK", "20")),
    "MAX_OUTPUT_TOKENS": int(os.getenv("SPECIALS_MAX_OUTPUT_TOKENS", "16000")),
    "MAX_INPUT_CHARS": int(os.getenv("SPECIALS_MAX_INPUT_CHARS", "40000")),
    "TIMEOUT": int(os.getenv("SPECIALS_TIMEOUT", "300")),
    "IMAGES": os.getenv("SPECIALS_IMAGES", "true").lower() == "true",  # one photo per recommended special
    "IMAGE_MODEL": os.getenv("SPECIALS_IMAGE_MODEL", "gpt-image-2"),
    "IMAGE_SIZE": os.getenv("SPECIALS_IMAGE_SIZE", "1536x1024"),
    "IMAGE_QUALITY": os.getenv("SPECIALS_IMAGE_QUALITY", "medium"),
    "DISPATCH": os.getenv("SPECIALS_DISPATCH", "queue"),  # "inline" runs in the web process (tests, local)
}

REPORT_CHAIN = {
    "ENABLED": os.getenv("REPORT_CHAIN_ENABLED", "true").lower() == "true",
    "MAX_TOTAL_AI_CALLS": int(os.getenv("REPORT_CHAIN_MAX_AI_CALLS", "100")),
}
REVIEW_ANALYSIS_DISPATCH = os.getenv("REVIEW_ANALYSIS_DISPATCH", "queue")  # "inline" runs in the request (tests only)
RESEARCH_MAX_CANDIDATES = int(os.getenv("RESEARCH_MAX_CANDIDATES", "30"))
RESEARCH_MAX_COMPETITORS = int(os.getenv("RESEARCH_MAX_COMPETITORS", "8"))
RESEARCH_MAX_DISCOVERY_DISTANCE_METERS = int(os.getenv("RESEARCH_MAX_DISCOVERY_DISTANCE_METERS", "30000"))
RESEARCH_MAX_REVIEWS = int(os.getenv("RESEARCH_MAX_REVIEWS", "100"))
RESEARCH_MAX_RETRIES = int(os.getenv("RESEARCH_MAX_RETRIES", "2"))
RESEARCH_MAX_WEB_RESEARCH_OPERATIONS = int(os.getenv("RESEARCH_MAX_WEB_RESEARCH_OPERATIONS", "9"))

# Market data acquisition pipeline (apps/market_data). All limits and windows are configurable.
def _env_decimal_text(name):
    return os.getenv(name, "").strip()

FIRECRAWL_API_KEY = os.getenv("FIRECRAWL_API_KEY", "")
FIRECRAWL_BASE_URL = os.getenv("FIRECRAWL_BASE_URL", "https://api.firecrawl.dev/v2")
FIRECRAWL_TIMEOUT = int(os.getenv("FIRECRAWL_TIMEOUT", "60"))
FIRECRAWL_WEBHOOK_SECRET = os.getenv("FIRECRAWL_WEBHOOK_SECRET", "")
# Public base URL (e.g. https://app.example.com) used to register crawl webhooks. Blank means poll only.
FIRECRAWL_WEBHOOK_BASE_URL = os.getenv("FIRECRAWL_WEBHOOK_BASE_URL", "").rstrip("/")
FIRECRAWL_MAX_ACTIVE_JOBS = int(os.getenv("FIRECRAWL_MAX_ACTIVE_JOBS", "5"))
FIRECRAWL_COST_PER_PAGE_USD = _env_decimal_text("FIRECRAWL_COST_PER_PAGE_USD")
SERPAPI_API_KEY = os.getenv("SERPAPI_API_KEY", "")
SERPAPI_BASE_URL = os.getenv("SERPAPI_BASE_URL", "https://serpapi.com/search.json")
SERPAPI_TIMEOUT = int(os.getenv("SERPAPI_TIMEOUT", "30"))
SERPAPI_COST_PER_SEARCH_USD = _env_decimal_text("SERPAPI_COST_PER_SEARCH_USD")
MARKET_DATA = {
    "MAX_COMPETITORS": int(os.getenv("MARKET_DATA_MAX_COMPETITORS", "12")),
    "PRICE_CHECK_MAX_COMPETITORS": int(os.getenv("MARKET_DATA_PRICE_CHECK_MAX_COMPETITORS", "40")),  # menu reads are cached by hash; peers are chosen from these by menu
    "PRICE_CHECK_MAX_DISTANCE_METERS": int(os.getenv("MARKET_DATA_PRICE_CHECK_MAX_DISTANCE_METERS", "32187")),  # hard outer radius for sparse markets (20 mi by default)
    # Google searches that find rivals the AI search missed (one text search each, no AI): what a guest would type for this kind of menu
    "PRICE_CHECK_SEARCHES": [q.strip() for q in os.getenv("MARKET_DATA_PRICE_CHECK_SEARCHES", "").split(",") if q.strip()],
    "PRICE_CHECK_SWEEP_MAX": int(os.getenv("MARKET_DATA_PRICE_CHECK_SWEEP_MAX", "45")),  # places the Google sweep queues menu reads for
    "PRICE_CHECK_CANDIDATES": int(os.getenv("MARKET_DATA_PRICE_CHECK_CANDIDATES", "45")),  # menu price check: fewer rivals, each costs a menu read
    # Owners review the list: our picks plus their own additions, never more than this.
    "MAX_OWNER_COMPETITORS": int(os.getenv("MARKET_DATA_MAX_OWNER_COMPETITORS", "15")),
    # Owner-started competitive analyses per organization per 30 days (staff runs don't count).
    "OWNER_RUNS_PER_30_DAYS": int(os.getenv("MARKET_DATA_OWNER_RUNS_PER_30_DAYS", "1")),
    "PRICE_CHECK_DISH_SEARCH": os.getenv("MARKET_DATA_PRICE_CHECK_DISH_SEARCH", "false").lower() == "true",
    "PRICE_CHECK_OWNER_RUNS_PER_30_DAYS": int(os.getenv("MARKET_DATA_PRICE_CHECK_OWNER_RUNS_PER_30_DAYS", "3")),  # full checks an owner can start; staff runs do not count
    "PRICE_CHECK_MAX_OWNER_PLACES": int(os.getenv("MARKET_DATA_PRICE_CHECK_MAX_OWNER_PLACES", "10")),  # restaurants an owner can add by name
    "PRICE_CHECK_LOCAL_MILES": int(os.getenv("MARKET_DATA_PRICE_CHECK_LOCAL_MILES", "5")),  # within this many miles a rival is flagged as local
    "PRICE_CHECK_AI_SEARCH": os.getenv("MARKET_DATA_PRICE_CHECK_AI_SEARCH", "false").lower() == "true",
    # PriceGap discovers in bands: dense markets can finish at five miles; sparse markets expand gradually.
    "PRICE_CHECK_DISCOVERY_STRATEGY": os.getenv("MARKET_DATA_PRICE_CHECK_DISCOVERY_STRATEGY", "staged").strip().lower(),
    "PRICE_CHECK_DISCOVERY_RADII_MILES": tuple(int(value) for value in os.getenv("MARKET_DATA_PRICE_CHECK_DISCOVERY_RADII_MILES", "5,10,20").split(",") if value.strip().isdigit() and int(value) > 0),
    "PRICE_CHECK_DISCOVERY_LOCAL_TARGET": int(os.getenv("MARKET_DATA_PRICE_CHECK_DISCOVERY_LOCAL_TARGET", "12")),
    "PRICE_CHECK_DISCOVERY_MAX_QUERIES": int(os.getenv("MARKET_DATA_PRICE_CHECK_DISCOVERY_MAX_QUERIES", "4")),
    "PRICE_CHECK_DISCOVERY_TARGET": int(os.getenv("MARKET_DATA_PRICE_CHECK_DISCOVERY_TARGET", "20")),
    "PRICE_CHECK_DISCOVERY_FALLBACK_MIN": int(os.getenv("MARKET_DATA_PRICE_CHECK_DISCOVERY_FALLBACK_MIN", "12")),
    "PRICE_CHECK_TILES": int(os.getenv("MARKET_DATA_PRICE_CHECK_TILES", "3")),
    "PRICE_CHECK_TILE_SPAN_KM": int(os.getenv("MARKET_DATA_PRICE_CHECK_TILE_SPAN_KM", "60")),
    "PRICE_CHECK_SWEEP_REQUESTS": int(os.getenv("MARKET_DATA_PRICE_CHECK_SWEEP_REQUESTS", "90")),
    "PRICE_CHECK_CELL_CACHE_DAYS": int(os.getenv("MARKET_DATA_PRICE_CHECK_CELL_CACHE_DAYS", "6")),  # shared map-cell search results; 0 = off. Keep under the 30-day Google retention
    "PRICE_CHECK_SWEEP_PAGES": int(os.getenv("MARKET_DATA_PRICE_CHECK_SWEEP_PAGES", "3")),
    "PRICE_CHECK_SWEEP_NEW_FOR_NEXT_PAGE": int(os.getenv("MARKET_DATA_PRICE_CHECK_SWEEP_NEW_FOR_NEXT_PAGE", "6")),
    "PRICE_CHECK_SWEEP_KEEP": int(os.getenv("MARKET_DATA_PRICE_CHECK_SWEEP_KEEP", "60")),
    "PRICE_CHECK_SITE_BLOCK_ATTEMPTS": int(os.getenv("MARKET_DATA_PRICE_CHECK_SITE_BLOCK_ATTEMPTS", "2")),
    "PRICE_CHECK_DISH_SEARCHES": int(os.getenv("MARKET_DATA_PRICE_CHECK_DISH_SEARCHES", "8")),
    "PRICE_CHECK_DISH_PER_SEARCH": int(os.getenv("MARKET_DATA_PRICE_CHECK_DISH_PER_SEARCH", "12")),
    "DISCOVERY_CANDIDATES": int(os.getenv("MARKET_DATA_DISCOVERY_CANDIDATES", "15")),
    "DISCOVERY_SEARCH_CONTEXT": os.getenv("MARKET_DATA_DISCOVERY_SEARCH_CONTEXT", "low"),
    "DISCOVERY_MAX_OUTPUT_TOKENS": int(os.getenv("MARKET_DATA_DISCOVERY_MAX_OUTPUT_TOKENS", "8000")),
    "MAX_DISTANCE_METERS": int(os.getenv("MARKET_DATA_MAX_DISTANCE_METERS", "40000")),
    "MATCH_THRESHOLD": float(os.getenv("MARKET_DATA_MATCH_THRESHOLD", "0.52")),
    "REVIEW_LIMIT": int(os.getenv("MARKET_DATA_REVIEW_LIMIT", "50")),
    "REVIEW_IGNORE_EMPTY": os.getenv("MARKET_DATA_REVIEW_IGNORE_EMPTY", "true").lower() == "true",
    "REVIEW_WINDOW_DAYS": int(os.getenv("MARKET_DATA_REVIEW_WINDOW_DAYS", "90")),
    "REVIEW_REFRESH_DAYS": int(os.getenv("MARKET_DATA_REVIEW_REFRESH_DAYS", "15")),
    "FREE_CRAWL": os.getenv("MARKET_DATA_FREE_CRAWL", "false" if "test" in sys.argv else "true").lower() == "true",  # try a plain HTTP fetch before paying for Firecrawl
    "FREE_CRAWL_PAGE_LIMIT": int(os.getenv("MARKET_DATA_FREE_CRAWL_PAGE_LIMIT", "12")),
    "FREE_CRAWL_DEPTH": int(os.getenv("MARKET_DATA_FREE_CRAWL_DEPTH", "2")),
    "FREE_CRAWL_TIMEOUT": int(os.getenv("MARKET_DATA_FREE_CRAWL_TIMEOUT", "10")),
    "FREE_CRAWL_MAX_SECONDS": int(os.getenv("MARKET_DATA_FREE_CRAWL_MAX_SECONDS", "75")),
    "FREE_CRAWL_MAX_BYTES": int(os.getenv("MARKET_DATA_FREE_CRAWL_MAX_BYTES", "2000000")),
    "FREE_CRAWL_PDF_PAGES": int(os.getenv("MARKET_DATA_FREE_CRAWL_PDF_PAGES", "8")),
    "FREE_CRAWL_DELAY_SECONDS": float(os.getenv("MARKET_DATA_FREE_CRAWL_DELAY_SECONDS", "0.5")),
    "FREE_CRAWL_USER_AGENT": os.getenv("MARKET_DATA_FREE_CRAWL_USER_AGENT", "AppertivoBot/1.0 (restaurant menu research)"),
    "CRAWL_PAGE_LIMIT": int(os.getenv("MARKET_DATA_CRAWL_PAGE_LIMIT", "25")),
    "CRAWL_DEPTH": int(os.getenv("MARKET_DATA_CRAWL_DEPTH", "2")),
    "CRAWL_POLL_SECONDS": int(os.getenv("MARKET_DATA_CRAWL_POLL_SECONDS", "60")),
    "CRAWL_SLOT_RETRY_SECONDS": int(os.getenv("MARKET_DATA_CRAWL_SLOT_RETRY_SECONDS", "20")),
    "CRAWL_MAX_WAIT_SECONDS": int(os.getenv("MARKET_DATA_CRAWL_MAX_WAIT_SECONDS", "1800")),
    "OPENAI_POLL_SECONDS": int(os.getenv("MARKET_DATA_OPENAI_POLL_SECONDS", "10")),
    "OPENAI_MAX_WAIT_SECONDS": int(os.getenv("MARKET_DATA_OPENAI_MAX_WAIT_SECONDS", "900")),
    "MENU_MAX_OUTPUT_TOKENS": int(os.getenv("MARKET_DATA_MENU_MAX_OUTPUT_TOKENS", "32000")),
    # Menu tagging is simple classification: routed as "low_cost" (Gemini by default). Blank = use routing.
    "MENU_TAG_PROVIDER": os.getenv("MARKET_DATA_MENU_TAG_PROVIDER", ""),
    "MENU_TAG_MODEL": os.getenv("MARKET_DATA_MENU_TAG_MODEL", ""),
    "MENU_TAG_MAX_OUTPUT_TOKENS": int(os.getenv("MARKET_DATA_MENU_TAG_MAX_OUTPUT_TOKENS", "8000")),
    "MENU_MAX_IMAGES": int(os.getenv("MARKET_DATA_MENU_MAX_IMAGES", "12")),
    "MENU_IMAGES_PER_CALL": int(os.getenv("MARKET_DATA_MENU_IMAGES_PER_CALL", "4")),
    "MENU_IMAGE_MAX_BYTES": int(os.getenv("MARKET_DATA_MENU_IMAGE_MAX_BYTES", str(8 * 1024 * 1024))),
    "MENU_AI_TIMEOUT": int(os.getenv("MARKET_DATA_MENU_AI_TIMEOUT", "240")),
    # Outscraper answers review requests synchronously and can take several minutes for a 90-day window.
    "REVIEWS_TIMEOUT": int(os.getenv("MARKET_DATA_REVIEWS_TIMEOUT", "300")),
    "MENU_IMAGE_TIMEOUT": int(os.getenv("MARKET_DATA_MENU_IMAGE_TIMEOUT", "20")),
    "MAX_ATTEMPTS": int(os.getenv("MARKET_DATA_MAX_ATTEMPTS", "4")),
    "RETRY_BASE_SECONDS": int(os.getenv("MARKET_DATA_RETRY_BASE_SECONDS", "15")),
    "RETRY_MAX_SECONDS": int(os.getenv("MARKET_DATA_RETRY_MAX_SECONDS", "300")),
    "RUN_BUDGET_USD": _env_decimal_text("MARKET_DATA_RUN_BUDGET_USD"),
    "COMPETITOR_SET_DAYS": int(os.getenv("MARKET_DATA_COMPETITOR_SET_DAYS", "90")),
    "CRAWL_CACHE_DAYS": int(os.getenv("MARKET_DATA_CRAWL_CACHE_DAYS", "30")),
    "SEARCH_CACHE_DAYS": int(os.getenv("MARKET_DATA_SEARCH_CACHE_DAYS", "14")),
    "REGION_CACHE_DAYS": int(os.getenv("MARKET_DATA_REGION_CACHE_DAYS", "14")),
    # Regional culinary profile: one grounded OpenAI web-search call per town, shared by every restaurant there.
    "FOOD_TRENDS_CACHE_DAYS": int(os.getenv("MARKET_DATA_FOOD_TRENDS_CACHE_DAYS", "30")),
    "FOOD_TRENDS_SCHEDULED": os.getenv("MARKET_DATA_FOOD_TRENDS_SCHEDULED", "true").lower() == "true",
    "FOOD_TRENDS_SEARCH_CONTEXT": os.getenv("MARKET_DATA_FOOD_TRENDS_SEARCH_CONTEXT", "medium"),
    "FOOD_TRENDS_MAX_OUTPUT_TOKENS": int(os.getenv("MARKET_DATA_FOOD_TRENDS_MAX_OUTPUT_TOKENS", "12000")),
    "REGION_PROFILE_CACHE_DAYS": int(os.getenv("MARKET_DATA_REGION_PROFILE_CACHE_DAYS", "90")),
    "REGION_PROFILE_SEARCH_CONTEXT": os.getenv("MARKET_DATA_REGION_PROFILE_SEARCH_CONTEXT", "medium"),
    "REGION_PROFILE_MAX_OUTPUT_TOKENS": int(os.getenv("MARKET_DATA_REGION_PROFILE_MAX_OUTPUT_TOKENS", "16000")),
    # Async Outscraper requests (Google reviews): requests in flight across runs, polling, and how long to wait.
    # One-venue review backfill (staff): window and a hard cap on reviews requested per backfill.
    "BACKFILL_DAYS": int(os.getenv("MARKET_DATA_BACKFILL_DAYS", "120")),
    "BACKFILL_MAX_REVIEWS": int(os.getenv("MARKET_DATA_BACKFILL_MAX_REVIEWS", "200")),
    "OUTSCRAPER_MAX_ACTIVE": int(os.getenv("MARKET_DATA_OUTSCRAPER_MAX_ACTIVE", "3")),
    "OUTSCRAPER_POLL_SECONDS": int(os.getenv("MARKET_DATA_OUTSCRAPER_POLL_SECONDS", "45")),
    "OUTSCRAPER_MAX_WAIT_SECONDS": int(os.getenv("MARKET_DATA_OUTSCRAPER_MAX_WAIT_SECONDS", "2700")),
    # "queue" defers to the Procrastinate worker. Tests use "inline" or patch the dispatcher.
    "DISPATCH": os.getenv("MARKET_DATA_DISPATCH", "queue"),
    # A Procrastinate worker can disappear while its job remains `doing`. The
    # recovery sweep only touches jobs whose worker heartbeat (or last start
    # event when the worker row is gone) is older than this window.
    "STALE_JOB_TIMEOUT_SECONDS": int(os.getenv("MARKET_DATA_STALE_JOB_TIMEOUT_SECONDS", "120")),
    "STALE_JOB_MAX_RECOVERIES": int(os.getenv("MARKET_DATA_STALE_JOB_MAX_RECOVERIES", "2")),
    "LIST_REMINDER_HOURS": int(os.getenv("MARKET_DATA_LIST_REMINDER_HOURS", "24")),
}

# Public base URL, used in emails, canonical links, and the sitemap. No trailing slash.
# Public sample report: id of a finished AcquisitionRun to show with names hidden. Blank = no sample page.
SAMPLE_REPORT_RUN_ID = os.getenv("SAMPLE_REPORT_RUN_ID", "").strip()
SITE_URL = os.getenv("SITE_URL", "http://localhost:8000").rstrip("/")
PUBLIC_INDEX_HOSTS = {host.strip().lower() for host in os.getenv("PUBLIC_INDEX_HOSTS", "appertivo.com,www.appertivo.com").split(",") if host.strip()}
SITE_NAME = "Appertivo"

# Transactional email. With no EMAIL_HOST the console backend prints messages (local development only).
# Any SMTP provider works; the provider is the product owner's choice.
EMAIL_HOST = os.getenv("EMAIL_HOST", "")
CLOUDFLARE_API_KEY = os.getenv("CLOUDFLARE_API_KEY", "")
CLOUDFLARE_ACCOUNT_ID = os.getenv("CLOUDFLARE_ACCOUNT_ID", "")
CLOUDFLARE_AUTH_EMAIL = os.getenv("CLOUDFLARE_AUTH_EMAIL", "")  # only for a legacy Global API Key
# Order: explicit EMAIL_BACKEND, else Cloudflare's REST API when a Cloudflare key is set (many hosts, Railway included,
# block outbound SMTP), else SMTP when EMAIL_HOST is set, else print to the console.
if CLOUDFLARE_API_KEY:
    _default_email_backend = "apps.accounts.cloudflare_email.EmailBackend"
elif EMAIL_HOST:
    _default_email_backend = "django.core.mail.backends.smtp.EmailBackend"
else:
    _default_email_backend = "django.core.mail.backends.console.EmailBackend"
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", _default_email_backend)
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "465" if EMAIL_HOST == "smtp.mx.cloudflare.net" else "587"))
# Cloudflare Email Service over SMTP: the username is the literal "api_token" and the password is the API token,
# so with CLOUDFLARE_API_KEY set no separate user or password variables are needed.
_CLOUDFLARE_SMTP = EMAIL_HOST == "smtp.mx.cloudflare.net"
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "api_token" if _CLOUDFLARE_SMTP else "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD") or (os.getenv("CLOUDFLARE_API_KEY", "") if _CLOUDFLARE_SMTP else "")
# Port 465 is implicit TLS (Cloudflare Email Service, many others); 587 uses STARTTLS. Django allows only one of the two.
EMAIL_USE_SSL = os.getenv("EMAIL_USE_SSL", "true" if EMAIL_PORT == 465 else "false").lower() == "true"
EMAIL_USE_TLS = (not EMAIL_USE_SSL) and os.getenv("EMAIL_USE_TLS", "true").lower() == "true"
EMAIL_TIMEOUT = int(os.getenv("EMAIL_TIMEOUT", "10"))
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "Appertivo <hello@localhost>")
SERVER_EMAIL = os.getenv("SERVER_EMAIL", DEFAULT_FROM_EMAIL)
PASSWORD_RESET_TIMEOUT = int(os.getenv("PASSWORD_RESET_TIMEOUT_SECONDS", str(3 * 60 * 60)))

# Send server error tracebacks to stdout so they appear in Railway's logs.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False}},
}

# Public contact address shown on legal pages. Leave blank to omit.
CONTACT_EMAIL = os.getenv("APPERTIVO_CONTACT_EMAIL", "ian@appertivo.com")  # shown on the site and receives /contact/ messages


# Tests create many users and log in often; a fast hasher keeps the suite quick. Never used outside the test runner.
if "test" in sys.argv:
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# Shared cache in the database so every web process, the job worker and each deploy see the same saved results
# (the default per-process memory cache is wiped by each deploy and differs between workers). Table made by `createcachetable`.
if "test" in sys.argv:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.db.DatabaseCache", "LOCATION": "django_cache", "TIMEOUT": 86400 * 7}}

# Error tracking. Set SENTRY_DSN on the host to turn it on; blank (and always under the test runner) = off.
# send_default_pii stays False: no cookies, IP addresses or user details are attached to events.
SENTRY_DSN = os.getenv("SENTRY_DSN", "").strip()
if SENTRY_DSN and "test" not in sys.argv:
    import sentry_sdk

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        environment=os.getenv("SENTRY_ENVIRONMENT", "production"),
        release=os.getenv("SENTRY_RELEASE") or os.getenv("RAILWAY_GIT_COMMIT_SHA") or None,
        send_default_pii=False,
        traces_sample_rate=float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0")),
    )

# Getting-started emails (first-tool nudge after 1 day, check-in after 7). Only accounts created on or after
# LIFECYCLE_EMAILS_SINCE get them, so turning this on never mails people who signed up earlier.
LIFECYCLE_EMAILS_ENABLED = os.getenv("LIFECYCLE_EMAILS_ENABLED", "true").lower() == "true"
LIFECYCLE_EMAILS_SINCE = os.getenv("LIFECYCLE_EMAILS_SINCE", "2026-12-12")
LIFECYCLE_EMAILS_MAX_PER_RUN = int(os.getenv("LIFECYCLE_EMAILS_MAX_PER_RUN", "50"))

# Delivery menu builder: one capped call per build, run as a job. Identical builds are answered from the saved one.
DELIVERY_BUILDER = {
    "MAX_PER_DAY": int(os.getenv("DELIVERY_BUILDER_MAX_PER_DAY", "3")),  # per organization
    "MAX_INPUT_TOKENS": int(os.getenv("DELIVERY_BUILDER_MAX_INPUT_TOKENS", "120000")),
    "MAX_OUTPUT_TOKENS": int(os.getenv("DELIVERY_BUILDER_MAX_OUTPUT_TOKENS", "16000")),
    "TIMEOUT": int(os.getenv("DELIVERY_BUILDER_TIMEOUT", "600")),
    "DISPATCH": os.getenv("DELIVERY_BUILDER_DISPATCH", "queue"),  # "inline" only in tests
}

# Staff prompt lab: one capped call per experiment, run as a job. Identical experiments are answered from the saved run.
PRICE_CHECK_MATCH = {  # the model pass that picks matching dishes in the menu price check
    "MAX_INPUT_TOKENS": int(os.getenv("PRICE_CHECK_MATCH_MAX_INPUT_TOKENS", "120000")),
    "MAX_OUTPUT_TOKENS": int(os.getenv("PRICE_CHECK_MATCH_MAX_OUTPUT_TOKENS", "40000")),  # reasoning tokens count against this
    "REASONING": os.getenv("PRICE_CHECK_MATCH_REASONING", "high"),  # low, medium or high
    "MAX_PER_DAY": int(os.getenv("PRICE_CHECK_MATCH_MAX_PER_DAY", "5")),
    "TIMEOUT": int(os.getenv("PRICE_CHECK_MATCH_TIMEOUT", "900")),
    "DISPATCH": os.getenv("PRICE_CHECK_MATCH_DISPATCH", "queue"),  # "inline" only in tests
}

# Legacy workflow tests exercise the original catalog. Deployments always restrict it to staff.
STAFF_ONLY_TOOLS = "test" not in sys.argv

# Stripe. Keys and Price IDs live only in the environment. With no key, nothing can be bought and the site says so.
RAILWAY_PUBLIC_DOMAIN = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "").strip()
if not STRIPE_SECRET_KEY or STRIPE_SECRET_KEY.startswith("whsec_"):
    STRIPE_SECRET_KEY = os.getenv("STRIPE_PRIVATE_KEY", "").strip()
STRIPE_CATALOG_READY = os.getenv("STRIPE_CATALOG_READY", "true").lower() == "true"
STRIPE_PROD_1TIME = os.getenv("STRIPE_PROD_1TIME", "").strip()
STRIPE_PROD_SUB_ID = os.getenv("STRIPE_PROD_SUB_ID", "").strip()
STRIPE_TEST_PROD_MON = os.getenv("STRIPE_TEST_PROD_MON", "").strip()
STRIPE_TEST_PROD_SUB = os.getenv("STRIPE_TEST_PROD_SUB", "").strip()
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")
STRIPE_PRICE_ONE_TIME = os.getenv("STRIPE_PRICE_ONE_TIME", "")  # the $39, 30-day pass (a one-time Price)
STRIPE_PRICE_MONTHLY = os.getenv("STRIPE_PRICE_MONTHLY", "")  # the $29 a month monitoring plan (a recurring Price)
BILLING_PASS_DAYS = int(os.getenv("BILLING_PASS_DAYS", "30"))
BILLING_ENFORCED = os.getenv("BILLING_ENFORCED", "false").lower() == "true"  # false: every owner keeps free access (nothing is on sale). true: PriceGap needs a pass or monitoring.

# Outreach previews (apps/prospects): a personalised preview page and one drafted email per restaurant we already know. Staff review and send.
PROSPECT_PREVIEW_USERNAMES = tuple(
    name.strip().lower() for name in os.getenv("PROSPECT_PREVIEW_USERNAMES", "ian").split(",") if name.strip()
)
PROSPECTS = {
    "SWEEP_CRON": os.getenv("PROSPECTS_SWEEP_CRON", "7,37 * * * *"),  # finds new restaurants with a menu and drafts them
    "SEND_CRON": os.getenv("PROSPECTS_SEND_CRON", "*/10 * * * *"),  # sends approved emails that are due
    "SWEEP_BATCH": int(os.getenv("PROSPECTS_SWEEP_BATCH", "25")),
    "MIN_PEERS": 3,  # nearby places that must have a matching dish before we say anything about its price
    "MIN_GAP_DOLLARS": 2,
    "MIN_GAP_PCT": 8,
    "MAX_GAP_PCT": 50,  # bigger gaps are usually a bad match (a starter against an entree), so they are never a hook
    "RADIUS_KM": 40,
    "MAX_NEARBY": 30,
    "PREVIEW_DISHES": 4,
    "MAX_PER_DAY": int(os.getenv("PROSPECTS_MAX_PER_DAY", "30")),
    "SEND_START_HOUR": 9, "SEND_END_HOUR": 16,  # local time (TIME_ZONE); nothing is sent outside it
    "FROM_EMAIL": os.getenv("PROSPECTS_FROM_EMAIL", ""),  # blank = DEFAULT_FROM_EMAIL. Best a separate address or domain from account emails
    "SENDER_NAME": os.getenv("PROSPECTS_SENDER_NAME", "Ian"),
    "POSTAL_ADDRESS": os.getenv("PROSPECTS_POSTAL_ADDRESS", ""),  # required by CAN-SPAM; nothing is sent from the app until it is set
    # AI copy is an optional, review-only assist. It never replaces the factual draft or sends by itself.
    "AI_COPY_MAX_PER_DAY": int(os.getenv("PROSPECTS_AI_COPY_MAX_PER_DAY", "20")),
    "AI_COPY_MAX_OUTPUT_TOKENS": int(os.getenv("PROSPECTS_AI_COPY_MAX_OUTPUT_TOKENS", "900")),
    "MIN_FIT_SCORE": int(os.getenv("PROSPECTS_MIN_FIT_SCORE", "60")),
    "MIN_QUALITY_SCORE": int(os.getenv("PROSPECTS_MIN_QUALITY_SCORE", "60")),
}

# Staff social content studio: one grounded copy pack plus one crop-safe image. Nothing is published automatically.
SOCIAL_CONTENT = {
    "MAX_PER_DAY": int(os.getenv("SOCIAL_CONTENT_MAX_PER_DAY", "10")),
    "MAX_OUTPUT_TOKENS": int(os.getenv("SOCIAL_CONTENT_MAX_OUTPUT_TOKENS", "2400")),
    "IMAGES": os.getenv("SOCIAL_CONTENT_IMAGES", "true").lower() == "true",
    "IMAGE_MODEL": os.getenv("SOCIAL_CONTENT_IMAGE_MODEL", "gpt-image-2"),
    "IMAGE_SIZE": os.getenv("SOCIAL_CONTENT_IMAGE_SIZE", "1536x1024"),
    "IMAGE_QUALITY": os.getenv("SOCIAL_CONTENT_IMAGE_QUALITY", "medium"),
    "DISPATCH": os.getenv("SOCIAL_CONTENT_DISPATCH", "queue"),
}

# Weekly monitoring for the monthly plan (apps/monitoring).
MONITORING = {
    "ENABLED": os.getenv("MONITORING_ENABLED", "true").lower() == "true",
    "WEEKLY_CRON": os.getenv("MONITORING_WEEKLY_CRON", "0 14 * * 1"),  # Mondays 14:00 UTC (6 or 7 am Pacific)
    "MAX_PER_WEEKLY_RUN": int(os.getenv("MONITORING_MAX_PER_WEEKLY_RUN", "100")),  # restaurants checked per Monday
    "ON_DEMAND_PER_7_DAYS": int(os.getenv("MONITORING_ON_DEMAND_PER_7_DAYS", "2")),  # owner-started checks, per organization (the weekly one does not count)
    "SEARCH_NEW_COMPETITORS": os.getenv("MONITORING_SEARCH_NEW_COMPETITORS", "true").lower() == "true",  # re-run the Google sweep each check (capped by PRICE_CHECK_SWEEP_REQUESTS)
    "BUDGET_USD": os.getenv("MONITORING_BUDGET_USD", "3.00"),
    "GIVE_UP_HOURS": int(os.getenv("MONITORING_GIVE_UP_HOURS", "8")),
    "MIN_CHANGE": os.getenv("MONITORING_MIN_CHANGE", "0.25"),  # price moves smaller than this many dollars are not reported
}

PRICE_CHECK_REPORT_CACHE_SECONDS = 0 if "test" in sys.argv else int(os.getenv("PRICE_CHECK_REPORT_CACHE_SECONDS", "21600"))  # the PriceGap page keeps its comparison this long unless menus or matches change

PRICE_CHECK_DISH_QUERY = {  # "what do rivals charge for X?": one model call that picks the matching rival dishes
    "MAX_INPUT_TOKENS": int(os.getenv("PRICE_CHECK_DISH_QUERY_MAX_INPUT_TOKENS", "120000")),
    "MAX_OUTPUT_TOKENS": int(os.getenv("PRICE_CHECK_DISH_QUERY_MAX_OUTPUT_TOKENS", "16000")),  # reasoning tokens count against this
    "REASONING": os.getenv("PRICE_CHECK_DISH_QUERY_REASONING", "medium"),
    "MAX_PER_DAY": int(os.getenv("PRICE_CHECK_DISH_QUERY_MAX_PER_DAY", "10")),  # per organization
    "MAX_MILES": int(os.getenv("PRICE_CHECK_DISH_QUERY_MAX_MILES", "20")),  # only rivals this close are searched or shown
    "TIMEOUT": int(os.getenv("PRICE_CHECK_DISH_QUERY_TIMEOUT", "600")),
    "DISPATCH": os.getenv("PRICE_CHECK_DISH_QUERY_DISPATCH", "queue"),  # "inline" only in tests
}

MENU_OPPORTUNITIES = {  # paid owner analysis: one large-context call over the stored regional profile and all saved menus
    "PROVIDER": os.getenv("MENU_OPPORTUNITIES_PROVIDER", "openai"),
    "MODEL": os.getenv("MENU_OPPORTUNITIES_MODEL", "gpt-5"),
    "MAX_PER_DAY": int(os.getenv("MENU_OPPORTUNITIES_MAX_PER_DAY", "3")),
    "MAX_INPUT_TOKENS": int(os.getenv("MENU_OPPORTUNITIES_MAX_INPUT_TOKENS", "250000")),
    "MAX_OUTPUT_TOKENS": int(os.getenv("MENU_OPPORTUNITIES_MAX_OUTPUT_TOKENS", "8000")),
    "TIMEOUT": int(os.getenv("MENU_OPPORTUNITIES_TIMEOUT", "600")),
    "DISPATCH": os.getenv("MENU_OPPORTUNITIES_DISPATCH", "queue"),  # "inline" only in tests
}

PROMPT_LAB = {
    "MAX_RUNS_PER_DAY": int(os.getenv("PROMPT_LAB_MAX_RUNS_PER_DAY", "40")),
    "MAX_INPUT_TOKENS": int(os.getenv("PROMPT_LAB_MAX_INPUT_TOKENS", "250000")),
    "MAX_OUTPUT_TOKENS": int(os.getenv("PROMPT_LAB_MAX_OUTPUT_TOKENS", "48000")),
    "TIMEOUT": int(os.getenv("PROMPT_LAB_TIMEOUT", "900")),
    "DISPATCH": os.getenv("PROMPT_LAB_DISPATCH", "queue"),  # "inline" only in tests
}

REPAIR_SECRET = os.getenv("SENTRY_REPAIR_SECRET", "").strip()
REPAIR_PROJECT = os.getenv("SENTRY_REPAIR_PROJECT_ID", "").strip()
REPAIR_ORG = os.getenv("SENTRY_REPAIR_ORG", "").strip()
REPAIR_TOKEN = os.getenv("REPAIR_GITHUB_TOKEN", "").strip()
REPAIR_QUEUE = os.getenv("REPAIR_GITHUB_QUEUE", "").strip()
