"""Fetch layer: RSS/Atom + Hacker News (Algolia) + X via FxTwitter RSS.

No LLM key needed.

Output is a plain list of item dicts (JSON-serializable) so the summarize
layer can run later, on another machine, or twice with different models.
"""
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

UA = {"User-Agent": "horizon-brief/0.1 (+https://github.com/fenflan/horizon-brief)"}
ATOM = "{http://www.w3.org/2005/Atom}"


def _get(url, timeout=30):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _is_transient(exc):
    """Worth retrying: rate limit / server error / network-level failure.

    A 4xx (dead feed URL, gone account) will not heal in seconds, so it
    fails fast instead of burning the retry budget on every run.
    """
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code == 429 or exc.code >= 500
    return isinstance(exc, (urllib.error.URLError, TimeoutError,
                            ConnectionError, OSError))


def _retry_after(exc):
    headers = getattr(exc, "headers", None) or getattr(exc, "hdrs", None)
    try:
        return min(max(float(headers.get("Retry-After")), 0.0), 30.0)
    except (AttributeError, TypeError, ValueError):
        return None


def _get_with_retry(url, retries=2, backoff=1.0, _get_fn=None,
                    _sleep=time.sleep):
    """GET with exponential backoff on transient failures only.

    ``retries`` is the number of *extra* attempts (clamped 0-5). Parse
    errors happen after this returns and are never retried: re-fetching
    the same malformed XML cannot fix it.
    """
    get = _get_fn or _get
    retries = max(0, min(int(retries), 5))
    for attempt in range(retries + 1):
        try:
            return get(url)
        except Exception as exc:
            if attempt >= retries or not _is_transient(exc):
                raise
            _sleep(_retry_after(exc) or backoff * 2 ** attempt)


def _clean(text):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")).strip()


def _parse_date(text):
    if not text:
        return None
    text = text.strip()
    parsed = None
    try:
        parsed = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        pass
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        # No zone in the feed (Atom without offset, RSS "-0000" = zone
        # unknown). Assume UTC: .timestamp() on a naive datetime reads
        # it in the host's local zone, shifting `published` by the UTC
        # offset and corrupting the hours-window cutoff.
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def parse_feed(xml_bytes, source_name):
    """Parse RSS 2.0 or Atom bytes into item dicts."""
    root = ET.fromstring(xml_bytes)
    items = []
    for node in root.iter("item"):  # RSS
        items.append({
            "title": _clean(node.findtext("title")),
            "url": (node.findtext("link") or "").strip(),
            "summary": _clean(node.findtext("description"))[:600],
            "source": source_name,
            "published": _parse_date(node.findtext("pubDate")),
        })
    for node in root.iter(f"{ATOM}entry"):  # Atom
        link = ""
        for lnk in node.findall(f"{ATOM}link"):
            if lnk.get("rel") in (None, "alternate"):
                link = lnk.get("href", "")
                break
        items.append({
            "title": _clean(node.findtext(f"{ATOM}title")),
            "url": link.strip(),
            "summary": _clean(node.findtext(f"{ATOM}summary") or node.findtext(f"{ATOM}content"))[:600],
            "source": source_name,
            "published": _parse_date(node.findtext(f"{ATOM}published") or node.findtext(f"{ATOM}updated")),
        })
    return [i for i in items if i["title"] and i["url"]]


def _as_entries(value):
    """Normalize a config list field to a list of entries, or None.

    A single feed/user written as a scalar or one mapping
    (``rss: https://…``, ``users: karpathy``) is natural shorthand for
    a one-entry list; iterating it directly would fetch one request
    per character (or per mapping key). Any other non-list container
    (e.g. ``rss: 123``) is invalid: return None so the caller records
    an error instead of crashing the whole briefing.
    """
    if value is None:
        return []
    if isinstance(value, (str, dict)):
        return [value]
    if isinstance(value, (list, tuple)):
        return list(value)
    return None


def fetch_rss(feeds, hours, now=None, retries=2, _get_fn=None,
              _sleep=time.sleep):
    entries = _as_entries(feeds)
    if entries is None:
        return [], [f"{feeds!r}: invalid feed list"]
    cutoff = (now or time.time()) - hours * 3600
    items, errors = [], []
    for feed in entries:
        if isinstance(feed, str):
            feed = {"name": feed, "url": feed}
        if not isinstance(feed, dict) or not feed.get("url"):
            # Malformed config entry (e.g. YAML `rss: [123]`): record and
            # skip. The except handler below calls feed.get(), so letting
            # this reach it would crash the whole briefing.
            errors.append(f"{feed!r}: invalid feed entry")
            continue
        try:
            raw = _get_with_retry(feed["url"], retries=retries,
                                  _get_fn=_get_fn, _sleep=_sleep)
            got = parse_feed(raw, feed.get("name") or feed["url"])
        except Exception as exc:  # one bad feed must not zero the briefing
            errors.append(f"{feed.get('name')}: {type(exc).__name__}")
            continue
        items += [i for i in got if i["published"] is None or i["published"] >= cutoff]
    return items, errors


def fetch_hackernews(cfg, hours, now=None, retries=2, _get_fn=None,
                     _sleep=time.sleep):
    if not cfg or not cfg.get("enabled"):
        return [], []
    cutoff = int((now or time.time()) - hours * 3600)
    query = urllib.parse.urlencode({
        "tags": "story",
        "numericFilters": f"created_at_i>{cutoff},points>{cfg.get('min_points', 50)}",
        "hitsPerPage": cfg.get("limit", 30)})
    url = "https://hn.algolia.com/api/v1/search_by_date?" + query
    try:
        data = json.loads(_get_with_retry(
            url, retries=cfg.get("retries", retries),
            _get_fn=_get_fn, _sleep=_sleep))
    except Exception as exc:
        return [], [f"hackernews: {type(exc).__name__}"]
    # Shape-check outside the JSON parse: Algolia returning a list, a
    # non-list "hits", or non-dict hits must degrade to an error record,
    # not crash the whole briefing (one bad source never zeroes it).
    hits = data.get("hits") if isinstance(data, dict) else None
    if not isinstance(hits, list):
        return [], ["hackernews: unexpected response shape"]
    items = [{
        "title": h.get("title") or "",
        "url": h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
        "summary": f"HN {h.get('points', 0)} points, {h.get('num_comments', 0)} comments.",
        "source": "Hacker News",
        "published": h.get("created_at_i"),
        "points": h.get("points", 0),
    } for h in hits if isinstance(h, dict) and h.get("title")]
    return items, []


def fetch_x_fxtwitter(cfg, hours, now=None, _get_fn=None, _sleep=time.sleep):
    """X/Twitter via FxTwitter public per-user RSS (no login/cookies).

    cfg: {enabled, users: ["karpathy", {user: OpenAI, category: labs}],
          delay_sec: 2.5, limit_per_user: 10, base_url: https://fxtwitter.com}
    Requests are strictly sequential with a delay: FxTwitter rate-limits
    bursts (HTTP 404/500). A failed account is retried once, then skipped --
    it never zeroes the whole source.
    """
    if not cfg or not cfg.get("enabled"):
        return [], []
    get = _get_fn or _get
    cutoff = (now or time.time()) - hours * 3600
    delay = float(cfg.get("delay_sec", 2.5))
    limit = int(cfg.get("limit_per_user", 10))
    base = (cfg.get("base_url") or "https://fxtwitter.com").rstrip("/")
    raw_users = _as_entries(cfg.get("users"))
    if raw_users is None:
        return [], [f"{cfg.get('users')!r}: invalid user list"]
    items, errors = [], []
    users = []
    for u in raw_users:
        if isinstance(u, str):
            users.append((u.lstrip("@"), None))
        elif isinstance(u, dict) and u.get("user"):
            users.append((str(u["user"]).lstrip("@"), u.get("category")))
    for i, (user, category) in enumerate(users):
        if i:
            _sleep(delay)
        got, last_exc = None, None
        for attempt in range(2):
            try:
                got = parse_feed(get(f"{base}/{user}/feed.xml"), f"X @{user}")
                break
            except Exception as exc:
                last_exc = exc
                if attempt == 0:
                    _sleep(max(delay * 2, 4.0))
        if got is None:
            errors.append(f"x @{user}: {type(last_exc).__name__}")
            continue
        kept = [it for it in got
                if it["published"] is None or it["published"] >= cutoff][:limit]
        for it in kept:
            it["category"] = category
        items += kept
    return items, errors


# Query params that identify the click, not the article. Everything else
# (e.g. ?id=123) is kept: it may be the only thing distinguishing two posts.
_TRACKING_PARAMS = {"utm", "fbclid", "gclid", "dclid", "msclkid", "mc_cid",
                    "mc_eid", "igshid", "spm", "ref_src"}


def _url_key(url):
    url = (url or "").strip()
    if not url:
        return ""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return url.lower()
    if not parts.netloc:  # not an absolute URL; compare as-is
        return url.rstrip("/").lower()
    query = urllib.parse.urlencode(sorted(
        (k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS))
    return urllib.parse.urlunsplit((
        parts.scheme.lower(), parts.netloc.lower(),
        parts.path.rstrip("/") or "/", query, ""))


def _title_key(title):
    # Unicode-aware: keep letters/digits from any script. An [a-z0-9] filter
    # reduces every CJK title to "", making distinct stories dedupe each other.
    return "".join(ch for ch in (title or "").casefold() if ch.isalnum())


def dedupe(items):
    seen_urls, seen_titles, out = set(), set(), []
    for item in items:
        url_key = _url_key(item.get("url"))
        title_key = _title_key(item.get("title"))
        # Empty keys (missing URL, punctuation-only title) never dedupe.
        if (url_key and url_key in seen_urls) or \
                (title_key and title_key in seen_titles):
            continue
        if url_key:
            seen_urls.add(url_key)
        if title_key:
            seen_titles.add(title_key)
        out.append(item)
    return out


def fetch_all(cfg, now=None):
    hours = cfg.get("hours", 24)
    try:
        retries = int(cfg.get("retries", 2))
    except (TypeError, ValueError):
        retries = 2
    rss_items, rss_errors = fetch_rss(
        cfg["sources"].get("rss"), hours, now, retries=retries)
    hn_items, hn_errors = fetch_hackernews(
        cfg["sources"].get("hackernews"), hours, now, retries=retries)
    x_items, x_errors = fetch_x_fxtwitter(cfg["sources"].get("x_fxtwitter"), hours, now)
    items = dedupe(rss_items + hn_items + x_items)
    counts = {}
    for item in items:
        counts[item["source"]] = counts.get(item["source"], 0) + 1
    return {"fetched_at": datetime.now(timezone.utc).isoformat(),
            "hours": hours, "source_counts": counts,
            "errors": rss_errors + hn_errors + x_errors, "items": items}
