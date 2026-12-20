import logging
import os
from logging.handlers import TimedRotatingFileHandler

CACHE_FILE_PATH = "/app/cache/search_cache.json"
LOG_FOLDER = "logs/"
LOG_FILENAME = "comic_downloader.log"
os.makedirs(LOG_FOLDER, exist_ok=True)

_LOG_FMT = logging.Formatter('%(asctime)s - %(levelname)s - %(name)s - %(message)s')
_root = logging.getLogger()
_LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
_root.setLevel(getattr(logging, _LOG_LEVEL, logging.INFO))

# Keep third-party HTTP libs at WARNING even when the app is at DEBUG —
# otherwise urllib3 and requests flood the log with connection internals.
logging.getLogger("urllib3").setLevel(logging.WARNING)
logging.getLogger("requests").setLevel(logging.WARNING)

# Add handlers explicitly so they work even when uvicorn has already
# configured the root logger (logging.basicConfig is a no-op in that case).
if not any(isinstance(h, logging.FileHandler) for h in _root.handlers):
    _fh = TimedRotatingFileHandler(
        os.path.join(LOG_FOLDER, LOG_FILENAME),
        when="midnight",
        backupCount=30,
        encoding="utf-8",
    )
    _fh.suffix = "%Y-%m-%d.log"
    _fh.setFormatter(_LOG_FMT)
    _root.addHandler(_fh)

if not any(
    isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
    for h in _root.handlers
):
    _sh = logging.StreamHandler()
    _sh.setFormatter(_LOG_FMT)
    _root.addHandler(_sh)

BASE_SEARCH_URL = "https://getcomics.org/page/{}/?s="
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}
COMICS_BASE_DIR = "comics"
# In-progress downloads land here (convert + tag + final-name) before the
# finished .cbz is moved into the library, so Komga never indexes a partial or
# untagged file. Leading dot → Komga's scanner ignores the folder.
STAGING_SUBDIR = ".downloads"
API_KEY = os.getenv("COMICVINE_API_KEY", "")
BASE_URL = "https://comicvine.gamespot.com/api"
# Simyan's HTTP cache + rate-limit buckets (SQLite). Persistent, next to the other caches
# (its default, ~/.cache, would be lost on every container recreate).
COMICVINE_CACHE_DIR = os.path.join(os.path.dirname(CACHE_FILE_PATH), "simyan")

# Define a User-Agent
HEADERS_APP = {
    'User-Agent': 'ComicApp/1.0 (https://comics.bifesserver.site)',
}

PUID = int(os.getenv("PUID", 1000))
PGID = int(os.getenv("PGID", 1000))

# Overridable only to point tests/runtime checks at a fake Metron server.
METRON_BASE_URL = os.getenv("METRON_BASE_URL", "https://metron.cloud/api").rstrip("/")
# Metron API token (Bearer) — metron.cloud account → API token. Env-only.
METRON_API_TOKEN = os.getenv("METRON_API_TOKEN", "")
# Legacy Basic-auth credentials: no longer used (mokkari is token-only); kept so the
# client can log a clear "set METRON_API_TOKEN" error instead of failing silently.
METRON_USER = os.getenv("METRON_USER", "")
METRON_PASS = os.getenv("METRON_PASS", "")
# Optional proxy for Metron API calls only (e.g. http://user:pass@host:port) —
# for when the server's IP is blocked by metron.cloud. Empty = direct. http(s)://
# proxies only (no SOCKS). Cover images are loaded by the browser, not proxied.
METRON_PROXY_URL = os.getenv("METRON_PROXY_URL", "")

# Komga read-list push (optional). Unset → the push route returns 400 and the UI
# hides the button. KOMGA_URL has no trailing slash (e.g. http://komga:25600).
KOMGA_URL = os.getenv("KOMGA_URL", "").rstrip("/")
KOMGA_API_KEY = os.getenv("KOMGA_API_KEY", "")

# Library folder per publisher: "Metron name=folder" pairs, comma separated, case-insensitive. A series keeps
# its Metron publisher; only the folder under COMICS_BASE_DIR changes (so DC series land in an existing "DC").
PUBLISHER_ALIASES = os.getenv("PUBLISHER_ALIASES", "DC Comics=DC,DC Studios=DC")

# Claude Haiku series-name fallback for manual downloads (optional). Unset key →
# disabled, behaviour unchanged. Only consulted when the deterministic title match
# found nothing (comic_search/llm_match.py).
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "") or "claude-haiku-5-5"

# Cloudflare "are you human" challenge solver (optional). Unset → every helper in
# downloader/cf_solver.py is a no-op and fetches use plain requests. Set to a
# FlareSolverr instance (e.g. http://flaresolverr:8191) to route HTML fetches
# through a headless browser and replay the returned CF clearance on downloads.
FLARESOLVERR_URL = os.getenv("FLARESOLVERR_URL", "").rstrip("/")
# Optional upstream proxy for the solver (single endpoint, no rotation). Unset → direct.
PROXY_URL = os.getenv("PROXY_URL", "")
CF_SOLVER_TIMEOUT = int(os.getenv("CF_SOLVER_TIMEOUT", "60000"))  # ms, FlareSolverr maxTimeout
