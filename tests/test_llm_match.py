"""Opt-in Haiku fallback for series-name matching: fail-closed, index-only, and
only consulted after the deterministic matcher found nothing."""
import pytest

import config
import web.worker as worker
from comic_search import llm_match


class _Reply:
    def __init__(self, text, leading_thinking=False):
        self._text = text
        self._thinking = leading_thinking

    def raise_for_status(self):
        pass

    def json(self):
        blocks = [{"type": "text", "text": self._text}]
        if self._thinking:  # Haiku 5.5 may lead with a block that has no "text" key
            blocks.insert(0, {"type": "thinking", "thinking": ""})
        return {"content": blocks}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(llm_match, "_cache", {})
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(config, "ANTHROPIC_MODEL", "claude-haiku-5-5")


def _post_returning(monkeypatch, text, calls=None):
    def _post(url, **kw):
        if calls is not None:
            calls.append(kw)
        return _Reply(text)
    monkeypatch.setattr("requests.post", _post)


def test_disabled_without_key_makes_no_call(monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    calls = []
    _post_returning(monkeypatch, '{"match": 0}', calls)
    assert llm_match.pick_matching_post("X", ["X #1 (2026)"]) is None
    assert calls == []


def test_picks_index(monkeypatch):
    _post_returning(monkeypatch, '{"match": 1}')
    assert llm_match.pick_matching_post("X", ["a", "b"]) == 1


def test_null_means_no_match(monkeypatch):
    _post_returning(monkeypatch, '{"match": null}')
    assert llm_match.pick_matching_post("X", ["a"]) is None


@pytest.mark.parametrize("text", [
    "no json here", 'Sure!\n{"match": 1}', '{"match": 5}', '{"match": -1}', '{"match": true}',
    '{"match": "0"}', '{"other": 0}', "{",
])
def test_garbage_or_out_of_range_is_none(monkeypatch, text):
    _post_returning(monkeypatch, text)
    assert llm_match.pick_matching_post("X", ["a", "b"]) is None


def test_http_failure_is_none_and_not_cached(monkeypatch):
    def _boom(*a, **k):
        raise RuntimeError("network down")
    monkeypatch.setattr("requests.post", _boom)
    assert llm_match.pick_matching_post("X", ["a"]) is None
    calls = []
    _post_returning(monkeypatch, '{"match": 0}', calls)
    assert llm_match.pick_matching_post("X", ["a"]) == 0  # transient failure didn't poison the cache
    assert len(calls) == 1


def test_same_question_is_cached(monkeypatch):
    calls = []
    _post_returning(monkeypatch, '{"match": 0}', calls)
    assert llm_match.pick_matching_post("X", ["a"]) == 0
    assert llm_match.pick_matching_post("X", ["a"]) == 0
    assert len(calls) == 1


def test_reads_text_block_after_a_thinking_block(monkeypatch):
    # Regression: live Haiku 5.5 reply started with a non-text block → KeyError 'text'.
    monkeypatch.setattr("requests.post", lambda *a, **k: _Reply('{"match": 0}', leading_thinking=True))
    assert llm_match.pick_matching_post("X", ["a"]) == 0


def test_request_shape(monkeypatch):
    calls = []
    _post_returning(monkeypatch, '{"match": 0}', calls)
    llm_match.pick_matching_post("My Series", ["My Series #1 (2026)"])
    kw = calls[0]
    assert kw["headers"]["x-api-key"] == "test-key"
    assert kw["json"]["model"] == "claude-haiku-5-5"
    assert kw["json"]["thinking"] == {"type": "disabled"}
    assert kw["json"]["output_config"] == {"effort": "low", "format": {"type": "json_schema", "schema": llm_match._SCHEMA}}
    assert llm_match._SCHEMA["required"] == ["match"] and llm_match._SCHEMA["additionalProperties"] is False
    assert "JSON" not in kw["json"]["messages"][0]["content"]  # shape comes from the schema, not the prompt
    assert "My Series" in kw["json"]["messages"][0]["content"]


# ── worker wire-in ────────────────────────────────────────────────────────────

def _page(*posts):
    html = "".join(
        f'<div class="post-info"><h1 class="post-title"><a href="https://getcomics.org/dc/{slug}/">{t}</a></h1></div>'
        for slug, t in posts
    )

    class _R:
        status_code = 200
        text = html
    return _R()


_SERIES = "absolute cassandra cain - the shadow's hand"


def test_worker_uses_llm_only_for_right_issue_candidates(monkeypatch):
    # name differs ("Shadows" – no apostrophe) so the deterministic match rejects #1;
    # #2 is the wrong issue and must never reach the model.
    page = _page(("a-1", "Absolute Cassandra Cain – The Shadows Hand #1 (2026)"),
                 ("a-2", "Absolute Cassandra Cain – The Shadows Hand #2 (2026)"))
    monkeypatch.setattr("requests.get", lambda *a, **k: page)
    seen = {}

    def _pick(name, titles):
        seen["titles"] = titles
        return 0
    monkeypatch.setattr(llm_match, "pick_matching_post", _pick)

    url, title = worker._search_for_issue("Absolute Cassandra Cain", _SERIES, "1", "1", None)
    assert url.endswith("/a-1/")
    assert seen["titles"] == ["Absolute Cassandra Cain – The Shadows Hand #1 (2026)"]


def test_worker_deterministic_hit_never_calls_llm(monkeypatch):
    page = _page(("a-1", "Absolute Cassandra Cain – The Shadow’s Hand #1 (2026)"))
    monkeypatch.setattr("requests.get", lambda *a, **k: page)

    def _pick(*a):
        raise AssertionError("LLM must not be consulted on a deterministic match")
    monkeypatch.setattr(llm_match, "pick_matching_post", _pick)

    url, _ = worker._search_for_issue("x", _SERIES, "1", "1", None)
    assert url.endswith("/a-1/")


def test_worker_llm_says_no_keeps_not_found(monkeypatch):
    page = _page(("a-1", "Totally Different Book #1 (2026)"))
    monkeypatch.setattr("requests.get", lambda *a, **k: page)
    monkeypatch.setattr(llm_match, "pick_matching_post", lambda *a: None)
    with pytest.raises(Exception, match="not found on getcomics.org"):
        worker._search_for_issue("x", _SERIES, "1", "1", None)


def test_worker_llm_never_sees_posts_of_another_volume_year(monkeypatch):
    """'What If…? Secret Wars #1 (2026)' must not be offered to the model for the 2015 'Secret Wars'."""
    page = _page(("w-1", "What If…? Secret Wars #1 (2026)"), ("s-1", "Secret Wars Prelude #1 (2015)"))
    monkeypatch.setattr("requests.get", lambda *a, **k: page)
    seen = {}

    def _pick(name, titles):
        seen["titles"] = titles
        return None
    monkeypatch.setattr(llm_match, "pick_matching_post", _pick)
    with pytest.raises(Exception, match="not found"):
        worker._search_for_issue("Secret Wars", "secret wars", "1", "1", None, series_year="2015")
    assert seen["titles"] == ["Secret Wars Prelude #1 (2015)"]          # the 2026 post was filtered out


@pytest.mark.parametrize("title,year,num,ok", [
    ("X #1 (2026)", "2015", "1", False), ("X #1 (2015)", "2015", "1", True), ("X #1 (2014)", "2015", "1", True),
    ("X #14 (2016)", "2015", "14", True), ("X #1 (2026)", None, "1", True), ("X #1 (2026)", "", "1", True),
    ("X #1 (2026)", "2015", "150", True),                              # long run: later years are plausible
])
def test_year_plausible(title, year, num, ok):
    assert worker._year_plausible(title, year, num) is ok
