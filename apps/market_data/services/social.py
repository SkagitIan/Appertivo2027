"""Social profile links for a venue, from data already collected (no provider calls).

Two sources:
- the restaurant's own website: every link on the crawled pages (footer included) and links written in the page text;
- Google results for the restaurant's name, kept only when the result title names the restaurant.

This records presence only. Follower counts and posting activity are not collected.
"""
import re
from urllib.parse import urlparse

from django.utils import timezone

from apps.market_data.models import SocialProfile

Platform = SocialProfile.Platform
Source = SocialProfile.Source

URL_IN_TEXT = re.compile(r"https?://[^\s)\]>\"']+", re.IGNORECASE)
HOSTS = {
    "instagram.com": Platform.INSTAGRAM, "facebook.com": Platform.FACEBOOK, "fb.com": Platform.FACEBOOK,
    "tiktok.com": Platform.TIKTOK, "twitter.com": Platform.X, "x.com": Platform.X, "youtube.com": Platform.YOUTUBE,
}
# First path segments that are never a profile (share buttons, posts, help pages, embeds).
NOT_PROFILES = {
    "sharer", "sharer.php", "share", "share.php", "intent", "p", "reel", "reels", "explore", "hashtag", "login", "plugins",
    "tr", "dialog", "watch", "embed", "events", "groups", "people", "posts", "photo", "photos", "photo.php", "story.php",
    "permalink.php", "home.php", "privacy", "policies", "help", "about", "legal", "search", "results", "stories", "tv",
    "accounts", "direct", "video", "videos", "tag", "music", "discover", "i", "home", "web", "pages", "profile.php",
}
STOPWORDS = {"the", "and", "restaurant", "bar", "grill", "cafe", "kitchen", "house", "pub", "at", "of", "&"}


def parse_profile(url):
    """Return (platform, handle, canonical_url) for a social profile link, or None."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return None
    host = (parsed.netloc or "").lower().split(":")[0]
    host = host[4:] if host.startswith("www.") else host
    host = host[2:] if host.startswith("m.") else host
    platform = HOSTS.get(host)
    if not platform:
        return None
    parts = [part for part in parsed.path.split("/") if part]
    if not parts:
        return None
    first = parts[0]
    if platform == Platform.YOUTUBE:
        if first.startswith("@"):
            handle = first
        elif first in {"channel", "c", "user"} and len(parts) > 1:
            handle = f"{first}/{parts[1]}"
        else:
            return None
    elif platform == Platform.TIKTOK:
        if not first.startswith("@"):
            return None
        handle = first
    else:
        if first.lower() in NOT_PROFILES or first.startswith("@"):
            return None
        handle = first
    handle = handle.strip().rstrip(".")[:200]
    if not re.fullmatch(r"[@\w.\-/%]+", handle):
        return None
    base = {Platform.INSTAGRAM: "https://www.instagram.com/", Platform.FACEBOOK: "https://www.facebook.com/",
            Platform.TIKTOK: "https://www.tiktok.com/", Platform.X: "https://x.com/", Platform.YOUTUBE: "https://www.youtube.com/"}[platform]
    return platform, handle.lower() if platform != Platform.YOUTUBE else handle, base + handle + "/"


def _name_words(name):
    words = re.findall(r"[a-z0-9]+", (name or "").lower().replace("'", ""))
    return [word for word in words if word not in STOPWORDS and len(word) > 1]


def title_names_venue(title, venue_name):
    """True when most of the venue's distinctive name words appear in the search result title."""
    words = _name_words(venue_name)
    if not words:
        return False
    title_text = (title or "").lower().replace("'", "")
    hits = sum(1 for word in words if word in title_text)
    return hits >= max(1, (len(words) + 1) // 2)


def website_links(venue):
    for page in venue.pages.all():
        for link in page.links or []:
            yield link, page.url
        for link in URL_IN_TEXT.findall(page.markdown or ""):
            yield link, page.url


def collect_social_links(venue):
    """Store social profiles found for a venue. Returns the number of profiles saved or refreshed."""
    found = {}
    for link, page_url in website_links(venue):
        profile = parse_profile(link)
        if profile:
            found.setdefault(profile[:2], (profile, Source.WEBSITE, page_url))
    for result in venue.search_results.all():
        profile = parse_profile(result.link)
        if profile and profile[:2] not in found and title_names_venue(result.title, venue.name):
            found[profile[:2]] = (profile, Source.SEARCH, result.link)
    now = timezone.now()
    for (platform, handle, url), source, found_url in found.values():
        SocialProfile.objects.update_or_create(
            venue=venue, platform=platform, handle=handle,
            defaults={"url": url[:1000], "source": source, "found_url": found_url[:1000], "found_at": now},
        )
    return len(found)
