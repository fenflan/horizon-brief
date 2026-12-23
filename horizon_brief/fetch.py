"""Fetch layer: RSS/Atom + Hacker News (Algolia). No LLM key needed.

Output is a plain list of item dicts (JSON-serializable) so the summarize
layer can run later, on another machine, or twice with different models.
"""
import json
import re
import time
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


def _clean(text):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")).strip()


def _parse_date(text):
    if not text:
        return None
    text = text.strip()
    try:
        return parsedate_to_datetime(text).timestamp()
    except (TypeError, ValueError):
        pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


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


def fetch_rss(feeds, hours, now=None):
    cutoff = (now or time.time()) - hours * 3600
    items, errors = [], []
    for feed in feeds or []:
        if isinstance(feed, str):
            feed = {"name": feed, "url": feed}
        try:
            got = parse_feed(_get(feed["url"]), feed.get("name") or feed["url"])
        except Exception as exc:  # one bad feed must not zero the briefing
            errors.append(f"{feed.get('name')}: {type(exc).__name__}")
            continue
        items += [i for i in got if i["published"] is None or i["published"] >= cutoff]
    return items, errors


def fetch_hackernews(cfg, hours, now=None):
    if not cfg or not cfg.get("enabled"):
        return [], []
    cutoff = int((now or time.time()) - hours * 3600)
    query = urllib.parse.urlencode({
        "tags": "story",
        "numericFilters": f"created_at_i>{cutoff},points>{cfg.get('min_points', 50)}",
        "hitsPerPage": cfg.get("limit", 30)})
    url = "https://hn.algolia.com/api/v1/search_by_date?" + query
    try:
        data = json.loads(_get(url))
    except Exception as exc:
        return [], [f"hackernews: {type(exc).__name__}"]
    items = [{
        "title": h.get("title") or "",
        "url": h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
        "summary": f"HN {h.get('points', 0)} points, {h.get('num_comments', 0)} comments.",
        "source": "Hacker News",
        "published": h.get("created_at_i"),
        "points": h.get("points", 0),
    } for h in data.get("hits", []) if h.get("title")]
    return items, []


def dedupe(items):
    seen, out = set(), []
    for item in items:
        key = re.sub(r"[?#].*$", "", item["url"]).rstrip("/").lower()
        title_key = re.sub(r"[^a-z0-9]+", "", item["title"].lower())
        if key in seen or title_key in seen:
            continue
        seen.add(key)
        seen.add(title_key)
        out.append(item)
    return out


def fetch_all(cfg, now=None):
    hours = cfg.get("hours", 24)
    rss_items, rss_errors = fetch_rss(cfg["sources"].get("rss"), hours, now)
    hn_items, hn_errors = fetch_hackernews(cfg["sources"].get("hackernews"), hours, now)
    items = dedupe(rss_items + hn_items)
    counts = {}
    for item in items:
        counts[item["source"]] = counts.get(item["source"], 0) + 1
    return {"fetched_at": datetime.now(timezone.utc).isoformat(),
            "hours": hours, "source_counts": counts,
            "errors": rss_errors + hn_errors, "items": items}
