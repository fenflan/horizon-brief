"""Render scored items as a Markdown briefing.

Feed titles, summaries, and source names are untrusted plain text, not
Markdown: a title like ``x](https://evil.example)`` must not become a
link, a newline in a summary must not forge a heading, and raw HTML
like ``<script>`` / ``<img onerror=...>`` must not survive into the
rendered page. Everything interpolated below is therefore flattened
to one line and escaped (Markdown specials and HTML metacharacters);
URLs get the characters that would break a ``(...)`` destination
percent-encoded (ordinary URLs pass through unchanged).
"""
import html
import re
from datetime import date

_MD_SPECIALS = re.compile(r"([\\`*_\[\]])")
# Characters that terminate or corrupt a Markdown link destination.
_URL_ENCODE = {" ": "%20", "(": "%28", ")": "%29", "<": "%3C", ">": "%3E",
               '"': "%22", "\\": "%5C", "`": "%60", "^": "%5E",
               "{": "%7B", "|": "%7C", "}": "%7D"}


def _plain(text):
    """Untrusted text as one line of literal text.

    HTML metacharacters are entity-escaped so feed content cannot
    inject markup (``<script>``, ``<img onerror>``, autolinks) when
    the Markdown is rendered to HTML; escaping ``&`` first (via
    ``html.escape``) also keeps a literal ``&lt;`` in a feed from
    being decoded back into ``<`` by the renderer.
    """
    flat = " ".join(str(text or "").split())
    return _MD_SPECIALS.sub(r"\\\1", html.escape(flat, quote=False))


def _url(url):
    return "".join(_URL_ENCODE.get(ch, ch) for ch in str(url or "").strip()
                   if ch in _URL_ENCODE or (ord(ch) > 0x20 and ord(ch) != 0x7F))


def render_markdown(scored, meta=None, top_n=20, title="Daily Briefing"):
    meta = meta or {}
    picked = scored[:top_n]
    lines = [f"# {_plain(title)} · {date.today().isoformat()}", ""]
    counts = meta.get("source_counts") or {}
    if counts:
        lines.append("> Sources: " + " · ".join(f"{_plain(k)} {v}" for k, v in counts.items())
                     + f" — {len(picked)} of {len(scored)} items shown")
        lines.append("")
    if picked:
        lines += ["## Top stories", ""]
        for i, item in enumerate(picked[:3], 1):
            lines.append(f"{i}. **[{_plain(item['title'])}]({_url(item['url'])})** "
                         f"({item['score']:.1f}) — {_plain(item.get('brief', ''))}")
        lines += ["", "## All items", ""]
        for item in picked:
            lines.append(f"### [{_plain(item['title'])}]({_url(item['url'])})")
            lines.append(f"*{_plain(item['source'])} · score {item['score']:.1f}*")
            lines.append("")
            if item.get("brief"):
                lines.append(_plain(item["brief"]))
                lines.append("")
    else:
        lines.append("_No items fetched in the window._")
    if meta.get("errors"):
        lines += ["", "---",
                  "Fetch errors: " + "; ".join(_plain(e) for e in meta["errors"])]
    return "\n".join(lines) + "\n"
