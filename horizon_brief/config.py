"""Config loading: YAML (small subset, stdlib-only) or JSON, plus env overrides.

Supported YAML subset: nested mappings by indentation, lists of scalars,
lists of mappings (indented or indentless, as PyYAML emits), quoted/plain
scalars, ints/floats/bools/null, comments.
That covers realistic briefing configs without a PyYAML dependency; if
PyYAML happens to be installed it is used instead.
"""
import json
import os


def _scalar(text):
    text = text.strip()
    if text in ("", "~", "null", "None"):
        return None
    if text.lower() in ("true", "yes"):
        return True
    if text.lower() in ("false", "no"):
        return False
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def _strip_comment(raw):
    # A " #" starts a comment only outside quotes: split(" #")
    # truncated quoted values like model: "gpt #1" to '"gpt'.
    # A quote opens a quoted scalar only where a scalar can start
    # (line start, or after ":", "-", ",", "[", "{"), so an
    # apostrophe in a plain scalar (note: don't # comment) does
    # not swallow the comment. Inside double quotes \" is escaped;
    # inside single quotes '' is an escaped quote.
    quote = None
    prev = ""  # last non-space char seen outside quotes
    i = 0
    while i < len(raw):
        ch = raw[i]
        if quote == '"':
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                quote = None
        elif quote == "'":
            if ch == "'" and raw[i + 1:i + 2] == "'":
                i += 2
                continue
            if ch == "'":
                quote = None
        elif ch in "\"'" and prev in ("", ":", "-", ",", "[", "{"):
            quote = ch
        elif ch == "#" and i > 0 and raw[i - 1] in " \t":
            return raw[:i]
        if not quote and ch not in " \t":
            prev = ch
        i += 1
    return raw


def parse_yaml_subset(text):
    lines = []
    for raw in text.splitlines():
        stripped = _strip_comment(raw).rstrip()
        if not stripped.strip() or stripped.strip().startswith("#"):
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        lines.append((indent, stripped.strip()))

    pos = 0

    def parse_block(indent):
        nonlocal pos
        if pos >= len(lines):
            return None
        if lines[pos][1].startswith("- "):
            items = []
            while pos < len(lines) and lines[pos][0] == indent and lines[pos][1].startswith("- "):
                first = lines[pos][1][2:].strip()
                if ":" in first and not first.startswith(("http://", "https://")):
                    # list of mappings: rewrite first key at deeper indent
                    lines[pos] = (indent + 2, first)
                    items.append(parse_block(indent + 2))
                else:
                    items.append(_scalar(first))
                    pos += 1
            return items
        mapping = {}
        while pos < len(lines) and lines[pos][0] == indent and not lines[pos][1].startswith("- "):
            key, _, rest = lines[pos][1].partition(":")
            key, rest = key.strip(), rest.strip()
            pos += 1
            if rest:
                mapping[key] = _scalar(rest)
            elif pos < len(lines) and (lines[pos][0] > indent or
                                       (lines[pos][0] == indent and
                                        lines[pos][1].startswith("- "))):
                # A block sequence may sit at the same indent as its
                # parent key ("indentless" sequences -- PyYAML's
                # default dump style). Requiring deeper indent made
                # `rss:` parse as None and silently dropped the list
                # and every key after it.
                mapping[key] = parse_block(lines[pos][0])
            else:
                mapping[key] = None
        return mapping

    return parse_block(lines[0][0]) if lines else {}


DEFAULTS = {
    "hours": 24,
    "retries": 2,  # extra attempts on transient fetch failures (429/5xx/network)
    "top_n": 20,
    "language": "en",
    "sources": {"rss": [], "hackernews": {"enabled": False, "min_points": 50, "limit": 30},
                "x_fxtwitter": {"enabled": False, "users": [], "delay_sec": 2.5,
                                "limit_per_user": 10}},
    "llm": {"base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini",
            "api_key_env": "OPENAI_API_KEY", "temperature": 0.3, "max_tokens": 8192},
}


def _merge(base, override):
    out = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        elif value is not None:
            out[key] = value
    return out


def load_config(path=None):
    cfg = {}
    if path:
        text = open(path, encoding="utf-8").read()
        if path.endswith(".json"):
            cfg = json.loads(text)
        else:
            try:
                import yaml  # optional
                cfg = yaml.safe_load(text) or {}
            except ImportError:
                cfg = parse_yaml_subset(text)
    cfg = _merge(DEFAULTS, cfg)
    # Environment overrides (highest precedence)
    if os.environ.get("HORIZON_BRIEF_BASE_URL"):
        cfg["llm"]["base_url"] = os.environ["HORIZON_BRIEF_BASE_URL"]
    if os.environ.get("HORIZON_BRIEF_MODEL"):
        cfg["llm"]["model"] = os.environ["HORIZON_BRIEF_MODEL"]
    if os.environ.get("HORIZON_BRIEF_API_KEY_ENV"):
        cfg["llm"]["api_key_env"] = os.environ["HORIZON_BRIEF_API_KEY_ENV"]
    return cfg
