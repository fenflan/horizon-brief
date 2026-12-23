"""Render scored items as a Markdown briefing."""
from datetime import date


def render_markdown(scored, meta=None, top_n=20, title="Daily Briefing"):
    meta = meta or {}
    picked = scored[:top_n]
    lines = [f"# {title} · {date.today().isoformat()}", ""]
    counts = meta.get("source_counts") or {}
    if counts:
        lines.append("> Sources: " + " · ".join(f"{k} {v}" for k, v in counts.items())
                     + f" — {len(picked)} of {len(scored)} items shown")
        lines.append("")
    if picked:
        lines += ["## Top stories", ""]
        for i, item in enumerate(picked[:3], 1):
            lines.append(f"{i}. **[{item['title']}]({item['url']})** ({item['score']:.1f}) — {item.get('brief', '')}")
        lines += ["", "## All items", ""]
        for item in picked:
            lines.append(f"### [{item['title']}]({item['url']})")
            lines.append(f"*{item['source']} · score {item['score']:.1f}*")
            lines.append("")
            if item.get("brief"):
                lines.append(item["brief"])
                lines.append("")
    else:
        lines.append("_No items fetched in the window._")
    if meta.get("errors"):
        lines += ["", "---", "Fetch errors: " + "; ".join(meta["errors"])]
    return "\n".join(lines) + "\n"
