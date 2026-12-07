"""Event validation, privacy-preserving visitor hashing and bot filtering.

Nothing here stores an IP address or user-agent. Both are used only to compute a
visitor hash with a random salt that changes every UTC day, so a visitor cannot be
followed from one day to the next and the hash cannot be reversed once the salt
has been discarded.
"""

import hashlib
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit

MAX_BODY_BYTES = 4096
MAX_PATH_LEN = 300
MAX_UTM_LEN = 100

BOT_RE = re.compile(
    r"bot|crawl|spider|slurp|scrap|fetch|preview|monitor|uptime|lighthouse|pagespeed|"
    r"headless|phantom|puppeteer|playwright|selenium|curl|wget|httpie|python-|requests|"
    r"aiohttp|go-http|java/|okhttp|axios|node-fetch|undici|libwww|facebookexternalhit|"
    r"embedly|whatsapp|telegram|discord|skype|bitly|feed|rss|archive|validator",
    re.IGNORECASE,
)
_HOST_RE = re.compile(r"^[a-z0-9.-]{1,253}$")
SITE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class Rejected(Exception):
    """The event was dropped. `reason` is short and safe to log or return."""

    def __init__(self, reason, status=400):
        super().__init__(reason)
        self.reason = reason
        self.status = status


@dataclass
class Event:
    site: str
    day: str  # YYYY-MM-DD, UTC
    ts: int  # unix seconds
    path: str
    referrer: str = ""
    utm_source: str = ""
    utm_medium: str = ""
    utm_campaign: str = ""
    device: str = ""
    visitor: str = ""

    def to_dict(self):
        return asdict(self)


COLUMNS = list(Event.__dataclass_fields__.keys())


def utc_now():
    return datetime.now(timezone.utc)


def is_bot(user_agent):
    if not user_agent or len(user_agent) < 10:
        return True
    return bool(BOT_RE.search(user_agent))


def visitor_hash(salt, site, ip, user_agent):
    raw = f"{salt}|{site}|{ip or ''}|{user_agent or ''}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def device_bucket(width):
    try:
        w = int(width)
    except (TypeError, ValueError):
        return ""
    if w <= 0:
        return ""
    if w < 768:
        return "mobile"
    if w < 1024:
        return "tablet"
    return "desktop"


def normalize_path(path):
    if not isinstance(path, str) or not path:
        return "/"
    path = path.split("#", 1)[0].split("?", 1)[0].strip()
    if not path.startswith("/"):
        # A full URL or something odd: keep only its path.
        path = urlsplit(path).path or "/"
        if not path.startswith("/"):
            path = "/" + path
    if path.endswith("/index.html"):
        path = path[: -len("index.html")]
    path = re.sub(r"/{2,}", "/", path)
    return path[:MAX_PATH_LEN]


def bare_host(host):
    host = (host or "").strip().lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    return host


def normalize_referrer(ref, own_host=""):
    if not isinstance(ref, str) or not ref:
        return ""
    ref = ref.strip().lower()
    if "://" in ref:
        ref = urlsplit(ref).hostname or ""
    ref = ref.split("/", 1)[0].split(":", 1)[0]
    ref = bare_host(ref)
    if not ref or not _HOST_RE.match(ref) or "." not in ref:
        return ""
    if own_host and ref == bare_host(own_host):
        return ""
    return ref


def clean_utm(value):
    if not isinstance(value, str):
        return ""
    value = value.strip().lower()[:MAX_UTM_LEN]
    return re.sub(r"[\x00-\x1f]", "", value)


def origin_allowed(origin, allowed):
    """`allowed` is a list of exact origins ("https://www.buildly.io") or "*"."""
    if not allowed:
        return False
    if "*" in allowed:
        return True
    if not origin:
        return False
    origin = origin.rstrip("/").lower()
    return any(origin == a.rstrip("/").lower() for a in allowed)


def build_event(payload, *, sites, origin, user_agent, ip, salt_for_day, now=None):
    """Validate a beacon payload and turn it into an Event.

    `sites` maps site id -> {"origins": [...]}. `salt_for_day(day)` returns that
    day's salt. Raises Rejected when the event must be dropped.
    """
    if not isinstance(payload, dict):
        raise Rejected("bad payload")
    site = payload.get("s") or payload.get("site")
    if not isinstance(site, str) or not SITE_ID_RE.match(site):
        raise Rejected("bad site")
    if site not in sites:
        raise Rejected("unknown site", 403)
    if not origin_allowed(origin, (sites[site] or {}).get("origins", [])):
        raise Rejected("origin not allowed", 403)
    if is_bot(user_agent):
        raise Rejected("bot", 202)

    now = now or utc_now()
    day = now.strftime("%Y-%m-%d")
    own_host = urlsplit(origin).hostname if origin and origin != "null" else ""
    utm = payload.get("u") or payload.get("utm") or {}
    if not isinstance(utm, dict):
        utm = {}

    return Event(
        site=site,
        day=day,
        ts=int(now.timestamp()),
        path=normalize_path(payload.get("p") or payload.get("path")),
        referrer=normalize_referrer(payload.get("r") or payload.get("referrer"), own_host),
        utm_source=clean_utm(utm.get("source")),
        utm_medium=clean_utm(utm.get("medium")),
        utm_campaign=clean_utm(utm.get("campaign")),
        device=device_bucket(payload.get("w") or payload.get("width")),
        visitor=visitor_hash(salt_for_day(day), site, ip, user_agent),
    )
