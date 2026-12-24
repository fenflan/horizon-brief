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


if __name__ == "__main__":
    unittest.main()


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
