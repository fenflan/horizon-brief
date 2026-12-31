"""Summarize layer: any OpenAI-compatible chat API, or an offline mock.

The LLM scores each item 0-10 and writes a one-line summary, returning a
JSON array. Parsing is defensive: fenced blocks and trailing prose are
tolerated, and any item the model drops keeps a fallback score so the
briefing never silently loses stories.
"""
import json
import math
import os
import re
import urllib.request

PROMPT = """You are the editor of a daily tech/AI briefing. For each numbered item,
score its importance for a technical reader (0-10) and write a one-sentence
summary in {language}. Return ONLY a JSON array, one object per item:
[{{"index": 0, "score": 8.5, "summary": "..."}}]

Items:
{items}"""


def build_prompt(items, language="en"):
    lines = [f"{i}. [{it['source']}] {it['title']} — {it.get('summary', '')[:300]}"
             for i, it in enumerate(items)]
    return PROMPT.format(language=language, items="\n".join(lines))


def parse_llm_json(text):
    text = re.sub(r"```(?:json)?", "", text or "")
    # Decode from each "[" instead of slicing first-"[" to last-"]":
    # bracketed prose around the array ("[draft] …", "… Note [1]", a
    # stray trailing "]") otherwise corrupts the slice, json.loads
    # fails, and every score is silently discarded. raw_decode stops
    # at the array's real end, so brackets inside summary strings and
    # in trailing prose are both harmless. Prefer the first list of
    # objects (the scores); a bare list in prose ("[1, 2]") must not
    # shadow it, but is kept as a fallback so "[]" still parses.
    decoder = json.JSONDecoder()
    fallback = None
    for match in re.finditer(r"\[", text):
        try:
            data, _ = decoder.raw_decode(text[match.start():])
        except json.JSONDecodeError:
            continue
        if isinstance(data, list):
            if any(isinstance(entry, dict) for entry in data):
                return data
            if fallback is None:
                fallback = data
    return fallback if fallback is not None else []


def _coerce_index(value):
    # Models sometimes quote the index ("0"); bool is an int subclass but
    # True/False is never a real index.
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value)
    return None


def _coerce_score(value, fallback=5.0):
    # "8.5" is usable; "high", None, NaN/inf must not crash the run or
    # poison the sort. Scores are defined on 0-10, so clamp outliers.
    try:
        score = float(value)
    except (TypeError, ValueError):
        return fallback
    if not math.isfinite(score):
        return fallback
    return max(0.0, min(10.0, score))


def apply_scores(items, scored):
    by_index = {}
    for s in scored:
        if isinstance(s, dict):
            index = _coerce_index(s.get("index"))
            if index is not None:
                by_index[index] = s
    out = []
    for i, item in enumerate(items):
        hit = by_index.get(i, {})
        brief = hit.get("summary")
        if not isinstance(brief, str) or not brief:
            brief = item.get("summary", "")
        out.append({**item,
                    "score": _coerce_score(hit.get("score", 5.0)),
                    "brief": brief[:400]})
    return sorted(out, key=lambda x: -x["score"])


def summarize_llm(items, cfg):
    llm = cfg["llm"]
    key = os.environ.get(llm.get("api_key_env", "OPENAI_API_KEY"), "")
    if not key:
        raise RuntimeError(f"missing API key: set ${llm.get('api_key_env')} (or use --mock)")
    payload = {"model": llm["model"], "temperature": llm.get("temperature", 0.3),
               "max_tokens": llm.get("max_tokens", 8192),
               "messages": [{"role": "user",
                             "content": build_prompt(items, cfg.get("language", "en"))}]}
    req = urllib.request.Request(
        llm["base_url"].rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.loads(resp.read())
    return apply_scores(items, parse_llm_json(data["choices"][0]["message"]["content"]))


KEYWORDS = {"release": 2, "launch": 2, "open source": 2, "model": 1, "agent": 1,
            "benchmark": 1, "security": 1, "vulnerability": 2, "paper": 1}


def summarize_mock(items, cfg=None):
    """Offline extractive fallback: keyword + HN-points scoring, no key."""
    scored = []
    for item in items:
        text = (item["title"] + " " + item.get("summary", "")).lower()
        score = 5.0 + sum(w for k, w in KEYWORDS.items() if k in text)
        score += min(item.get("points", 0) / 100.0, 2.0)
        scored.append({**item, "score": round(min(score, 10.0), 1),
                       "brief": item.get("summary", "")[:300]})
    return sorted(scored, key=lambda x: -x["score"])
