"""Standalone Railway entry point. No Django, database or job worker."""
from pathlib import Path

ROOT = Path(__file__).parent
PAGE = (ROOT / "splash.html").read_bytes()
ASSETS = {
    "/tokens.css": ("text/css", (ROOT / "static/site/css/tokens.css").read_bytes()),
    "/splash.css": ("text/css", (ROOT / "splash.css").read_bytes()),
    "/sw.js": ("application/javascript", b"""
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.registration.unregister()));
"""),
}


def application(environ, start_response):
    path = environ["PATH_INFO"]
    status = "200 OK" if path == "/" or path in ASSETS else "410 Gone"
    mime, body = ASSETS.get(path, ("text/html", PAGE))
    if environ["REQUEST_METHOD"] not in ("GET", "HEAD"):
        status, body = "410 Gone", b""
    start_response(status, [
        ("Content-Type", mime + "; charset=utf-8"),
        ("Content-Length", str(len(body))),
        ("Cache-Control", "no-store"),
        ("X-Content-Type-Options", "nosniff"),
    ])
    return [] if environ["REQUEST_METHOD"] == "HEAD" else [body]
