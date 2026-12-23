"""CLI: fetch / summarize / run — the two layers are independently runnable."""
import argparse
import json
import sys

from .config import load_config
from .fetch import fetch_all
from .render import render_markdown
from .summarize import summarize_llm, summarize_mock


def _write(path, text):
    if path and path != "-":
        open(path, "w", encoding="utf-8").write(text)
        print(f"wrote {path}", file=sys.stderr)
    else:
        sys.stdout.write(text)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="horizon-brief")
    parser.add_argument("--config", help="YAML/JSON config path")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_fetch = sub.add_parser("fetch", help="fetch only, write items JSON (no LLM key)")
    p_fetch.add_argument("--out", default="items.json")
    p_sum = sub.add_parser("summarize", help="summarize an items JSON into Markdown")
    p_sum.add_argument("items")
    p_sum.add_argument("--out", default="-")
    p_sum.add_argument("--mock", action="store_true", help="offline scoring, no API key")
    p_run = sub.add_parser("run", help="fetch + summarize in one go")
    p_run.add_argument("--out", default="-")
    p_run.add_argument("--mock", action="store_true")
    args = parser.parse_args(argv)
    cfg = load_config(args.config)

    if args.cmd == "fetch":
        result = fetch_all(cfg)
        _write(args.out, json.dumps(result, ensure_ascii=False, indent=2))
        print(f"fetched {len(result['items'])} items {result['source_counts']}", file=sys.stderr)
        return 0

    if args.cmd == "summarize":
        data = json.load(open(args.items, encoding="utf-8"))
        items, meta = data.get("items", data), data
    else:
        meta = fetch_all(cfg)
        items = meta["items"]
    scored = summarize_mock(items, cfg) if args.mock else summarize_llm(items, cfg)
    _write(args.out, render_markdown(scored, meta, top_n=cfg.get("top_n", 20)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
