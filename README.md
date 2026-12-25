# horizon-brief

A daily tech/AI briefing pipeline in two decoupled layers — **fetch** and
**summarize** — with a plain JSON file between them. Zero dependencies
(Python 3.9+ standard library only), any OpenAI-compatible API, Markdown out.

[中文说明](README_zh.md)

## Why decoupled?

Most digest tools weld fetching and LLM summarization into one run. That
breaks in boring ways: the model API is down so you lose the day's fetch;
you want to compare two models on the *same* items; you fetch on a server
with network access but summarize where your API key lives.

horizon-brief splits it:

```bash
# 1. Fetch only — no LLM key needed. Writes items.json.
python -m horizon_brief --config config.yaml fetch --out items.json

# 2. Summarize later / elsewhere / twice with different models.
DEEPSEEK_API_KEY=... python -m horizon_brief --config config.yaml \
    summarize items.json --out digest.md

# Or both at once; --mock scores offline with no key at all.
python -m horizon_brief --config config.yaml run --mock
```

Same `items.json`, two models, two editions — that is how the pipeline this
was distilled from runs in production (a MiniMax edition and a DeepSeek
edition from one morning fetch).

## Features

- **Sources**: RSS 2.0 / Atom feeds + Hacker News (Algolia API, points gate) + X/Twitter via FxTwitter public per-user RSS (`fxtwitter.com/<user>/feed.xml`, no login/cookies; sequential requests with delay, per-account failure skipped).
  One dead feed never zeroes the briefing; errors are reported, not fatal.
  Transient failures (429/5xx/network) retry with backoff (`retries: 2`,
  `Retry-After` honored, capped); a 4xx fails fast.
- **Dedupe** by normalized URL and title (Unicode-aware, so CJK titles
  don't collapse into one another; tracking params like `utm_*`/`fbclid`
  are stripped but meaningful ones like `?id=` are kept).
- **Any OpenAI-compatible endpoint**: OpenAI, DeepSeek, MiniMax, Ollama,
  vLLM… set `base_url` + `model` + `api_key_env` in YAML, or override with
  `HORIZON_BRIEF_BASE_URL` / `HORIZON_BRIEF_MODEL` env vars.
- **Defensive LLM parsing**: fenced JSON and trailing prose tolerated; items
  the model drops keep a fallback score instead of vanishing, and malformed
  scores (`"high"`, `null`, out-of-range) fall back or clamp instead of
  crashing the run.
- **Offline mock mode** for CI, demos, and key-less dry runs.
- **Config**: YAML (built-in subset parser; PyYAML used if present) or JSON.
  See [`config.example.yaml`](config.example.yaml).

## How it compares

| | horizon-brief | Horizon (upstream) | ai-news-brief | grok-ai-news-digest |
|---|---|---|---|---|
| Shape | 2-layer CLI, JSON between | full pipeline + MCP + email/webhook | hosted engine + Postgres/pgvector | single CLI |
| Dependencies | none (stdlib) | many | Postgres, pgvector, … | none |
| Sources | RSS/Atom, HN, X (FxTwitter RSS) | RSS, HN, GitHub, Telegram, X, Reddit… | 370+ incl. X/YouTube/Reddit | RSS only |
| LLM | any OpenAI-compatible | many providers | any OpenAI-compatible | Grok only |
| Fetch without key | yes, first-class | internal stage | no | n/a |
| Re-summarize same fetch | yes (dual editions) | not the model | no | no |

Pick Horizon if you want the full system, ai-news-brief if you want a hosted
multi-source engine. Pick horizon-brief if you want the smallest thing that
still separates *collecting* from *judging* — cron it, diff the editions,
swap models by editing one line.

## Output

See [`examples/sample-brief.md`](examples/sample-brief.md) — generated with
`--mock` from a real fetch (Simon Willison + OpenAI News + Hacker News).

## Tests

```bash
python -m unittest discover -s tests
```

## License

MIT. Distilled from a production daily-briefing setup; architecture inspired
by the open-source [Horizon](https://github.com/) pipeline family.
