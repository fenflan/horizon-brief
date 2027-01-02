import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from horizon_brief.config import load_config, parse_yaml_subset
from horizon_brief.fetch import dedupe, parse_feed
from horizon_brief.render import render_markdown
from horizon_brief.summarize import apply_scores, parse_llm_json, summarize_mock

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Big model release</title><link>https://example.com/a</link>
<description>Details &lt;b&gt;here&lt;/b&gt;</description>
<pubDate>Tue, 23 Dec 2026 01:00:00 GMT</pubDate></item>
<item><title>No link item</title><link></link><description>x</description></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>Atom post</title><link href="https://example.com/b"/>
<summary>hello</summary><published>2026-12-23T01:00:00Z</published></entry></feed>"""


class TestFetch(unittest.TestCase):
    def test_parse_rss_and_atom(self):
        rss = parse_feed(RSS, "Example")
        self.assertEqual(len(rss), 1)
        self.assertEqual(rss[0]["summary"], "Details here")
        self.assertIsNotNone(rss[0]["published"])
        atom = parse_feed(ATOM, "Example")
        self.assertEqual(atom[0]["url"], "https://example.com/b")

    def test_naive_feed_dates_are_utc_not_local(self):
        # Feeds that omit the zone (Atom without offset, RSS "-0000")
        # must not be read in the host's local timezone: on a UTC+8
        # machine that shifts `published` 8h and the hours-window
        # cutoff keeps/drops the wrong stories.
        from datetime import datetime, timezone
        expected = datetime(2026, 12, 27, 10, 0,
                            tzinfo=timezone.utc).timestamp()
        rss = (b'<rss version="2.0"><channel><item><title>T</title>'
               b'<link>https://example.com/a</link>'
               b'<pubDate>Sun, 27 Dec 2026 10:00:00 -0000</pubDate>'
               b'</item></channel></rss>')
        atom = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
                b'<title>T</title><link href="https://example.com/b"/>'
                b'<published>2026-12-27T10:00:00</published>'
                b'</entry></feed>')
        self.assertEqual(parse_feed(rss, "S")[0]["published"], expected)
        self.assertEqual(parse_feed(atom, "S")[0]["published"], expected)

    def test_dedupe_by_url_and_title(self):
        items = [{"title": "Same Story", "url": "https://x.com/a?utm=1"},
                 {"title": "same story!", "url": "https://y.com/b"},
                 {"title": "Other", "url": "https://x.com/a"},
                 {"title": "Third", "url": "https://z.com/c"}]
        self.assertEqual([i["title"] for i in dedupe(items)], ["Same Story", "Third"])

    def test_dedupe_keeps_distinct_cjk_titles(self):
        # Regression: an [a-z0-9] title key turned every CJK title into "",
        # so all but the first Chinese story were dropped as duplicates.
        items = [{"title": "人工智能新模型发布", "url": "https://a.com/1"},
                 {"title": "机器人走进工厂", "url": "https://b.com/2"},
                 {"title": "人工智能新模型发布！", "url": "https://c.com/3"}]
        self.assertEqual([i["title"] for i in dedupe(items)],
                         ["人工智能新模型发布", "机器人走进工厂"])

    def test_dedupe_url_query_semantics(self):
        # Meaningful params distinguish posts; tracking params do not.
        items = [{"title": "A", "url": "https://x.com/post?id=1"},
                 {"title": "B", "url": "https://x.com/post?id=2"},
                 {"title": "C", "url": "https://x.com/post?id=1&utm_source=hn"},
                 {"title": "D", "url": "https://X.com/post/?fbclid=zzz&id=2#top"}]
        self.assertEqual([i["title"] for i in dedupe(items)], ["A", "B"])

    def test_dedupe_empty_keys_never_collapse(self):
        items = [{"title": "!!!", "url": ""},
                 {"title": "???", "url": ""},
                 {"title": "", "url": "https://a.com/1"}]
        self.assertEqual(len(dedupe(items)), 3)


class TestConfig(unittest.TestCase):
    def test_yaml_subset(self):
        cfg = parse_yaml_subset(
            "hours: 12\nsources:\n  rss:\n    - name: A\n      url: https://a.example/feed\n"
            "  hackernews:\n    enabled: true\n    min_points: 100\n")
        self.assertEqual(cfg["hours"], 12)
        self.assertEqual(cfg["sources"]["rss"][0]["url"], "https://a.example/feed")
        self.assertIs(cfg["sources"]["hackernews"]["enabled"], True)

    def test_yaml_indentless_sequences(self):
        # Regression: YAML allows a block sequence at the same indent
        # as its parent key (PyYAML's default dump style). The subset
        # parser required deeper indent, so `rss:` became None and
        # the feeds plus every following key were silently dropped.
        cfg = parse_yaml_subset(
            "sources:\n  rss:\n  - name: A\n    url: https://a.example/feed\n"
            "  - name: B\n    url: https://b.example/feed\n"
            "  hackernews:\n    enabled: true\n    min_points: 100\n"
            "hours: 12\n")
        self.assertEqual([f["url"] for f in cfg["sources"]["rss"]],
                         ["https://a.example/feed", "https://b.example/feed"])
        self.assertIs(cfg["sources"]["hackernews"]["enabled"], True)
        self.assertEqual(cfg["sources"]["hackernews"]["min_points"], 100)
        self.assertEqual(cfg["hours"], 12)
        # Top-level indentless list of scalars, keys after it survive.
        cfg = parse_yaml_subset(
            "users:\n- karpathy\n- OpenAI\ntop_n: 5\n")
        self.assertEqual(cfg, {"users": ["karpathy", "OpenAI"], "top_n": 5})
        # An empty-valued key must not swallow the next sibling item
        # of an enclosing list (sequence indent below the key).
        cfg = parse_yaml_subset(
            "rss:\n  - name: A\n    category:\n  - name: B\n")
        self.assertEqual(cfg["rss"][0], {"name": "A", "category": None})
        self.assertEqual(cfg["rss"][1], {"name": "B"})

    def test_yaml_hash_inside_quotes_is_not_a_comment(self):
        # Regression: comments were stripped with split(" #") before
        # any quote handling, so a quoted value containing " #"
        # was silently truncated: model: "gpt #1" parsed as '"gpt'.
        cfg = parse_yaml_subset(
            'model: "gpt #1"  # trailing comment\n'
            "key: 'a # b' # comment\n"
            "plain: value # comment\n"
            "note: don't # comment\n"
            'escaped: "a \\" # b" # comment\n'
            "doubled: 'it''s # x' # comment\n"
            "users:\n  - \"a # b\"\n  - plain # comment\n")
        self.assertEqual(cfg["model"], "gpt #1")
        self.assertEqual(cfg["key"], "a # b")
        self.assertEqual(cfg["plain"], "value")
        self.assertEqual(cfg["note"], "don't")
        self.assertEqual(cfg["escaped"], 'a \\" # b')
        self.assertEqual(cfg["doubled"], "it''s # x")
        self.assertEqual(cfg["users"], ["a # b", "plain"])

    def test_env_override(self):
        os.environ["HORIZON_BRIEF_MODEL"] = "test-model"
        try:
            self.assertEqual(load_config()["llm"]["model"], "test-model")
        finally:
            del os.environ["HORIZON_BRIEF_MODEL"]


class TestSummarizeRender(unittest.TestCase):
    def test_parse_llm_json_fenced(self):
        text = 'Here:\n```json\n[{"index":0,"score":9,"summary":"s"}]\n```\ndone'
        self.assertEqual(parse_llm_json(text)[0]["score"], 9)
        self.assertEqual(parse_llm_json("no json"), [])

    def test_parse_llm_json_brackets_in_surrounding_prose(self):
        # Regression: the array was sliced from the first "[" to the
        # *last* "]", so trailing prose containing a bracket (a
        # citation like "[1]", a stray "]") made json.loads fail and
        # silently discarded every score the model returned -- despite
        # trailing prose being documented as tolerated. Bracketed
        # prose before the array broke it the same way.
        array = '[{"index":0,"score":9,"summary":"s [draft]"}]'
        for text in (array + " Note [1]",
                     array + "]",
                     "[draft] Here you go: " + array,
                     "Scores [1, 2] follow: " + array):
            self.assertEqual(parse_llm_json(text),
                             [{"index": 0, "score": 9,
                               "summary": "s [draft]"}], text)
        self.assertEqual(parse_llm_json("[]"), [])
        self.assertEqual(parse_llm_json("[not json]"), [])

    def test_apply_scores_fallback_and_sort(self):
        items = [{"title": "A", "url": "u1", "source": "S", "summary": "sa"},
                 {"title": "B", "url": "u2", "source": "S", "summary": "sb"}]
        scored = apply_scores(items, [{"index": 1, "score": 9.5, "summary": "brief b"}])
        self.assertEqual(scored[0]["title"], "B")
        self.assertEqual(scored[1]["score"], 5.0)  # dropped item kept, not lost

    def test_mock_and_render(self):
        items = [{"title": "New model release", "url": "https://e.com/1",
                  "source": "HN", "summary": "open source agent", "points": 200},
                 {"title": "Quiet post", "url": "https://e.com/2",
                  "source": "RSS", "summary": "nothing", "points": 0}]
        scored = summarize_mock(items)
        self.assertEqual(scored[0]["title"], "New model release")
        md = render_markdown(scored, {"source_counts": {"HN": 1, "RSS": 1}})
        self.assertIn("## Top stories", md)
        self.assertIn("https://e.com/1", md)


class TestRenderEscaping(unittest.TestCase):
    def test_untrusted_feed_text_cannot_inject_markdown(self):
        # Regression: titles/summaries were interpolated raw, so a feed
        # title could inject an arbitrary link and a newline in a
        # summary could forge a heading in the briefing.
        items = [{"title": "Big [Update] ](https://evil.example) x",
                  "url": "https://e.com/a b_(1)",
                  "source": "RSS\n## Injected", "score": 9.0,
                  "brief": "line1\n## Fake heading [click](https://evil.example)"}]
        md = render_markdown(items, {"source_counts": {"RSS\n## Injected": 1},
                                     "errors": ["feed\n## Also fake"]})
        import re
        # Only an *unescaped* ](url) would render as an injected link.
        self.assertIsNone(re.search(r"(?<!\\)\]\(https://evil\.example\)", md))
        self.assertNotIn("\n## Injected", md)
        self.assertNotIn("\n## Fake heading", md)
        self.assertNotIn("\n## Also fake", md)
        # The real link survives, with destination-breaking chars encoded.
        self.assertIn("](https://e.com/a%20b_%281%29)", md)

    def test_untrusted_feed_text_cannot_inject_raw_html(self):
        # Regression: Markdown specials were escaped but HTML
        # metacharacters were not, so a feed title/summary carrying
        # <script> or <img onerror=...> passed through verbatim and
        # executed / rendered as markup once the briefing Markdown
        # was converted to HTML.
        items = [{"title": "x <script>alert(1)</script> "
                           "<img src=x onerror=alert(2)>",
                  "url": "https://e.com/1",
                  "source": "RSS <b>bold</b>", "score": 9.0,
                  "brief": "brief <script>alert(3)</script> &lt;tag&gt;"}]
        md = render_markdown(
            items,
            {"source_counts": {"<i>HN</i>": 1},
             "errors": ["<script>alert(4)</script>"]},
            title="Daily <script>alert(5)</script>")
        self.assertNotIn("<script>", md)
        self.assertNotIn("<img", md)
        self.assertNotIn("<b>bold</b>", md)
        self.assertNotIn("<i>HN</i>", md)
        # The text itself survives, entity-escaped.
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", md)
        self.assertIn("&lt;img src=x onerror=alert(2)&gt;", md)
        # A literal entity in the feed must not decode back to "<".
        self.assertIn("&amp;lt;tag&amp;gt;", md)
        self.assertNotIn("&lt;tag&gt;", md)

    def test_ordinary_title_and_url_unchanged(self):
        items = [{"title": "Plain title", "url": "https://e.com/post?id=1&x=2",
                  "source": "HN", "score": 8.0, "brief": "A summary."}]
        md = render_markdown(items)
        self.assertIn("### [Plain title](https://e.com/post?id=1&x=2)", md)


class TestFetchRetry(unittest.TestCase):
    def _http_error(self, code, headers=None):
        import urllib.error
        return urllib.error.HTTPError(
            "https://f.example/feed", code, "err", headers or {}, None)

    def test_rss_recovers_from_transient_503(self):
        from horizon_brief.fetch import fetch_rss
        calls, sleeps = [], []

        def flaky(url):
            calls.append(url)
            if len(calls) < 3:
                raise self._http_error(503)
            return RSS

        items, errors = fetch_rss(
            [{"name": "F", "url": "https://f.example/feed"}], hours=24 * 365,
            _get_fn=flaky, _sleep=sleeps.append)
        self.assertEqual(len(items), 1)
        self.assertEqual(errors, [])
        self.assertEqual(sleeps, [1.0, 2.0])  # exponential backoff

    def test_rss_4xx_fails_fast(self):
        from horizon_brief.fetch import fetch_rss
        calls = []

        def gone(url):
            calls.append(url)
            raise self._http_error(404)

        items, errors = fetch_rss(
            [{"name": "F", "url": "https://f.example/feed"}], hours=24,
            _get_fn=gone, _sleep=lambda s: None)
        self.assertEqual((items, len(errors), len(calls)), ([], 1, 1))

    def test_rss_gives_up_after_retry_budget(self):
        from horizon_brief.fetch import fetch_rss
        calls = []

        def down(url):
            calls.append(url)
            raise self._http_error(500)

        items, errors = fetch_rss(
            [{"name": "F", "url": "https://f.example/feed"}], hours=24,
            retries=1, _get_fn=down, _sleep=lambda s: None)
        self.assertEqual((items, len(errors), len(calls)), ([], 1, 2))

    def test_retry_after_header_honored_and_capped(self):
        from horizon_brief.fetch import fetch_rss
        sleeps = []
        state = {"n": 0}

        def limited(url):
            state["n"] += 1
            if state["n"] == 1:
                raise self._http_error(429, {"Retry-After": "120"})
            return RSS

        items, _ = fetch_rss(
            [{"name": "F", "url": "https://f.example/feed"}], hours=24 * 365,
            _get_fn=limited, _sleep=sleeps.append)
        self.assertEqual(len(items), 1)
        self.assertEqual(sleeps, [30.0])  # capped, not 120

    def test_hackernews_retries_transient(self):
        import json as _json
        from horizon_brief.fetch import fetch_hackernews
        calls = []

        def flaky(url):
            calls.append(url)
            if len(calls) == 1:
                raise ConnectionError("reset")
            return _json.dumps({"hits": [
                {"title": "HN story", "url": "https://e.com/1",
                 "points": 200, "num_comments": 3,
                 "created_at_i": 1, "objectID": "1"}]}).encode()

        items, errors = fetch_hackernews(
            {"enabled": True}, hours=24, _get_fn=flaky,
            _sleep=lambda s: None)
        self.assertEqual(len(items), 1)
        self.assertEqual(errors, [])

    def test_malformed_source_shapes_do_not_zero_briefing(self):
        # Regression: shape checks sat outside the try blocks, so a
        # non-dict feed entry or unexpected Algolia payload raised
        # AttributeError and killed every other source too.
        import json as _json
        from horizon_brief.fetch import fetch_hackernews, fetch_rss
        items, errors = fetch_rss(
            [123, {"name": "F", "url": "https://f.example/feed"}],
            hours=24 * 365, _get_fn=lambda url: RSS,
            _sleep=lambda s: None)
        self.assertEqual(len(items), 1)
        self.assertEqual(len(errors), 1)
        for payload in (b"[1, 2]",
                        _json.dumps({"hits": "nope"}).encode()):
            items, errors = fetch_hackernews(
                {"enabled": True}, hours=24,
                _get_fn=lambda url, p=payload: p, _sleep=lambda s: None)
            self.assertEqual(items, [])
            self.assertEqual(len(errors), 1)
        mixed = _json.dumps({"hits": [123, {
            "title": "HN story", "objectID": "1",
            "created_at_i": 1}]}).encode()
        items, errors = fetch_hackernews(
            {"enabled": True}, hours=24,
            _get_fn=lambda url: mixed, _sleep=lambda s: None)
        self.assertEqual(len(items), 1)
        self.assertEqual(errors, [])

    def test_rss_scalar_or_dict_shorthand_is_one_feed(self):
        # Regression: `rss: https://…` (scalar, not a list) iterated
        # the string and fetched one request per character; a single
        # mapping iterated its keys. Both are one-feed shorthand.
        from horizon_brief.fetch import fetch_rss
        for feeds in ("https://f.example/feed",
                      {"name": "F", "url": "https://f.example/feed"}):
            calls = []
            items, errors = fetch_rss(
                feeds, hours=24 * 365,
                _get_fn=lambda url: calls.append(url) or RSS,
                _sleep=lambda s: None)
            self.assertEqual(calls, ["https://f.example/feed"])
            self.assertEqual(len(items), 1)
            self.assertEqual(errors, [])

    def test_rss_non_list_container_is_error_not_crash(self):
        # Regression: `rss: 123` raised TypeError and zeroed the
        # briefing instead of degrading to an error record.
        from horizon_brief.fetch import fetch_rss
        items, errors = fetch_rss(
            123, hours=24, _get_fn=lambda url: RSS,
            _sleep=lambda s: None)
        self.assertEqual(items, [])
        self.assertEqual(len(errors), 1)


class TestApplyScoresDefensive(unittest.TestCase):
    ITEMS = [{"title": "A", "url": "u1", "source": "S", "summary": "sa"}]

    def test_bad_scores_fall_back_not_crash(self):
        # Regression: float("high") / float(None) killed the whole run.
        for bad in ("high", None, float("nan"), float("inf"), [9]):
            scored = apply_scores(self.ITEMS,
                                  [{"index": 0, "score": bad, "summary": "x"}])
            self.assertEqual(scored[0]["score"], 5.0, bad)

    def test_string_score_and_index_and_clamp(self):
        scored = apply_scores(self.ITEMS,
                              [{"index": "0", "score": "8.5", "summary": "x"}])
        self.assertEqual(scored[0]["score"], 8.5)
        scored = apply_scores(self.ITEMS,
                              [{"index": 0, "score": 99, "summary": "x"}])
        self.assertEqual(scored[0]["score"], 10.0)
        scored = apply_scores(self.ITEMS,
                              [{"index": 0, "score": -3, "summary": "x"}])
        self.assertEqual(scored[0]["score"], 0.0)

    def test_non_string_summary_falls_back(self):
        scored = apply_scores(self.ITEMS,
                              [{"index": 0, "score": 9, "summary": 42}])
        self.assertEqual(scored[0]["brief"], "sa")


class TestFxTwitter(unittest.TestCase):
    def test_sequential_skip_and_category(self):
        from horizon_brief.fetch import fetch_x_fxtwitter
        calls = []

        def fake_get(url):
            calls.append(url)
            if "baduser" in url:
                raise OSError("500")
            return RSS

        cfg = {"enabled": True, "delay_sec": 0,
               "users": [{"user": "OpenAI", "category": "labs"}, "baduser"]}
        items, errors = fetch_x_fxtwitter(
            cfg, hours=24 * 365, _get_fn=fake_get, _sleep=lambda s: None)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source"], "X @OpenAI")
        self.assertEqual(items[0]["category"], "labs")
        self.assertEqual(len(errors), 1)  # bad account skipped, not fatal
        self.assertEqual(calls.count("https://fxtwitter.com/baduser/feed.xml"), 2)

    def test_scalar_or_dict_user_shorthand_is_one_account(self):
        # Regression: `users: karpathy` (scalar, not a list) iterated
        # the string and fetched single-letter accounts k/a/r/…;
        # `users: 123` crashed with TypeError.
        from horizon_brief.fetch import fetch_x_fxtwitter
        for users in ("karpathy", {"user": "karpathy"}):
            calls = []
            cfg = {"enabled": True, "delay_sec": 0, "users": users}
            items, errors = fetch_x_fxtwitter(
                cfg, hours=24 * 365,
                _get_fn=lambda url: calls.append(url) or RSS,
                _sleep=lambda s: None)
            self.assertEqual(calls, ["https://fxtwitter.com/karpathy/feed.xml"])
            self.assertEqual(len(items), 1)
            self.assertEqual(errors, [])
        items, errors = fetch_x_fxtwitter(
            {"enabled": True, "delay_sec": 0, "users": 123}, hours=24,
            _get_fn=lambda url: RSS, _sleep=lambda s: None)
        self.assertEqual(items, [])
        self.assertEqual(len(errors), 1)


if __name__ == "__main__":
    unittest.main()
