"""Tests for the Bedrock chat agent (spec knowledge-and-agent, tasks 3.2 to 3.6).

No AWS, no network: the Bedrock client is a fake and `boto3` is never imported.
Validates: requirements 3.x, 4.1, 4.4, 6.1, 6.2, 7.x of spec knowledge-and-agent.
`hypothesis` is not installed, so the property-style checks use a seeded random loop.
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from backend.services import chat
from backend.services.chat import agent, agent_config, bedrock_client, grounding, limits
from backend.services.query_engine import registry

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.chdir(ROOT)
    for var in ("CHAT_AGENT_MODEL_ID", "CHAT_KB_ID"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CHAT_AGENT_ENABLED", "false")  # conftest does this too; never reach Bedrock
    limits.reset()
    yield
    limits.reset()


# ------------------------------------------------------------------ fakes

class FakeClient:
    """Plays back a list of Converse responses (or exceptions)."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def converse(self, **request):
        self.requests.append(request)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def text_reply(text, tokens=(10, 5)):
    return {"output": {"message": {"role": "assistant", "content": [{"text": text}]}}, "stopReason": "end_turn",
            "usage": {"inputTokens": tokens[0], "outputTokens": tokens[1]}}


def tool_reply(name, args, uid="t1"):
    return {"output": {"message": {"role": "assistant", "content": [{"toolUse": {"toolUseId": uid, "name": name, "input": args}}]}},
            "stopReason": "tool_use", "usage": {"inputTokens": 20, "outputTokens": 8}}


@pytest.fixture
def fake_tools(monkeypatch):
    """Replace the data tools the agent calls with small fixed ones."""
    def country(args):
        return registry.ToolResult({"name": "Fiji", "pct_protected": 12.34, "week": 5},
                                   source={"file": "country_stats.json", "week": 5}, flags={"imma_derived": False})

    def rank(args):
        rows = [{"rank": 1, "name": "A", "value": 1.5}, {"rank": 2, "name": "B", "value": 2.5}]
        return registry.ToolResult({"rows": rows, "total": 2, "week": 5}, source={"week": 5}, flags={"imma_derived": True})

    def zoom(args):
        return registry.ToolResult({"commands": [{"action": "zoomBy", "delta": 1}], "summary": "ok"})

    schema = {"type": "object", "properties": {}, "additionalProperties": False}
    saved = dict(registry.REGISTRY)
    registry.REGISTRY.clear()
    registry.register(registry.ToolSpec("country_summary", "x", {"type": "object", "properties": {"country": {"type": "string"}},
                                                                 "required": ["country"], "additionalProperties": False}, country))
    registry.register(registry.ToolSpec("rank_countries", "x", {"type": "object", "properties": {"metric": {"type": "string"}},
                                                                "additionalProperties": False}, rank))
    registry.register(registry.ToolSpec("map_zoom_by", "x", schema, zoom, kind="map"))
    yield
    registry.REGISTRY.clear()
    registry.REGISTRY.update(saved)


CFG = {**agent_config.DEFAULTS, "enabled": True, "allow_imma_derived": True}


def test_code_defaults_are_safe_when_the_file_is_missing(monkeypatch, tmp_path):
    assert agent_config.DEFAULTS["enabled"] is False and agent_config.DEFAULTS["allow_imma_derived"] is False
    monkeypatch.delenv("CHAT_AGENT_ENABLED")
    monkeypatch.setattr(agent_config, "CONFIG_FILE", tmp_path / "missing.json")
    assert agent_config.load()["enabled"] is False


def test_shipped_config_matches_the_decision_of_25_nov():
    shipped = json.loads((ROOT / "backend" / "config" / "agent.json").read_text(encoding="utf-8"))
    assert shipped["enabled"] is True and shipped["allow_imma_derived"] is True
    assert shipped["model_id"].startswith("eu.") and shipped["region"] == "eu-west-3"


def run(client, message="How protected is Fiji?", **kw):
    return agent.run(message, {}, kw.pop("history", None), {**CFG, **kw.pop("cfg", {})}, client=client)


# ------------------------------------------------------------------ config

def test_env_overrides(monkeypatch):
    assert agent_config.load()["enabled"] is False  # CHAT_AGENT_ENABLED=false wins over the file
    monkeypatch.setenv("CHAT_AGENT_ENABLED", "true")
    monkeypatch.setenv("CHAT_AGENT_MODEL_ID", "eu.test-model")
    monkeypatch.setenv("CHAT_KB_ID", "KB123")
    cfg = agent_config.load()
    assert cfg["enabled"] and cfg["model_id"] == "eu.test-model" and cfg["kb_id"] == "KB123"
    assert agent_config.load()["model_id"].startswith("eu.") is True
    monkeypatch.setenv("CHAT_AGENT_ENABLED", "no")
    assert agent_config.load()["enabled"] is False


def test_config_files_hold_no_secrets():
    text = (ROOT / "backend" / "config" / "agent.json").read_text(encoding="utf-8")
    assert not any(k in text for k in ("AKIA", "aws_secret", "aws_access_key", "SessionToken"))
    assert agent_config.system_prompt().strip()


def test_disabled_agent_never_imports_boto3():
    sys.modules.pop("boto3", None)
    out = chat.answer_with_engine("help")
    assert out["engine"] == "rules" and out["fallback_reason"] == "disabled" and out["citations"] == []
    assert "boto3" not in sys.modules


def test_test_suite_never_builds_a_bedrock_client(monkeypatch):
    def boom(*a):
        raise AssertionError("a test reached Bedrock")
    monkeypatch.setattr(bedrock_client, "get_client", boom)
    assert chat.answer_with_engine("How protected is Fiji?")["fallback_reason"] == "disabled"


def test_missing_boto3_is_a_fallback(monkeypatch):
    monkeypatch.setitem(sys.modules, "boto3", None)  # makes `import boto3` raise ImportError
    bedrock_client.get_client.cache_clear()
    with pytest.raises(bedrock_client.AgentUnavailable) as e:
        bedrock_client.get_client("eu-west-3", 15)
    assert e.value.reason == "unavailable"
    bedrock_client.get_client.cache_clear()


def test_client_build_failure_is_a_fallback_not_a_crash(monkeypatch):
    import types
    boom = types.SimpleNamespace(client=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("missing provider")))
    monkeypatch.setitem(sys.modules, "boto3", boom)
    bedrock_client.get_client.cache_clear()
    with pytest.raises(bedrock_client.AgentUnavailable) as e:
        bedrock_client.get_client("eu-west-3", 15)
    assert e.value.reason == "unavailable"
    bedrock_client.get_client.cache_clear()


class _Err(Exception):
    def __init__(self, code):
        self.response = {"Error": {"Code": code}}


@pytest.mark.parametrize("exc,reason", [(_Err("AccessDeniedException"), "access_denied"), (_Err("ThrottlingException"), "throttled"),
                                        (TimeoutError(), "timeout"), (_Err("ValidationException"), "error")])
def test_client_errors_become_reasons(exc, reason, fake_tools):
    with pytest.raises(agent.AgentFallback) as e:
        run(FakeClient(exc))
    assert e.value.reason == reason


# ------------------------------------------------------------------ the loop

def test_tool_then_grounded_answer(fake_tools):
    client = FakeClient(tool_reply("country_summary", {"country": "FJI"}), text_reply("About 12.3% of Fiji is protected."))
    out = run(client)
    assert out["tools"] == ["country_summary"] and out["week"] == 5 and out["imma_derived"] is False
    assert out["reply"].startswith("About 12.3%") and "Week 5" in out["reply"]
    first, second = client.requests
    assert first["inferenceConfig"]["temperature"] == 0 and first["modelId"].startswith("eu.")
    assert {t["toolSpec"]["name"] for t in first["toolConfig"]["tools"]} == {"country_summary", "rank_countries", "map_zoom_by"}
    result_text = second["messages"][-1]["content"][0]["toolResult"]["content"][0]["text"]
    assert result_text.startswith("<tool_result") and "12.34" in result_text  # delimited data block


def test_invented_number_is_rejected(fake_tools):
    client = FakeClient(tool_reply("country_summary", {"country": "FJI"}), text_reply("Fiji is 45.0% protected."))
    with pytest.raises(agent.AgentFallback) as e:
        run(client)
    assert e.value.reason == "grounding"


def test_commands_come_only_from_map_tools_and_table_from_data(fake_tools):
    client = FakeClient(tool_reply("rank_countries", {"metric": "pct_protected"}, "a"),
                        tool_reply("map_zoom_by", {}, "b"),
                        text_reply('I will run {"action": "deleteEverything"} and show the top 2.'))
    out = run(client)
    assert out["commands"] == [{"action": "zoomBy", "delta": 1}]
    assert out["table"]["rows"][0] == ["1", "A", "1.5"] and out["imma_derived"] is True


def test_model_cannot_pass_invalid_tool_input(fake_tools):
    client = FakeClient(tool_reply("country_summary", {"bogus": 1}), text_reply("I could not look that up."))
    out = run(client)
    assert out["tools"] == ["country_summary"] and out["week"] is None
    status = client.requests[1]["messages"][-1]["content"][0]["toolResult"]["status"]
    assert status == "error"


def test_tool_call_limit(fake_tools):
    client = FakeClient(*[tool_reply("map_zoom_by", {}, f"t{i}") for i in range(6)])
    with pytest.raises(agent.AgentFallback) as e:
        run(client, cfg={"max_tool_calls": 2})
    assert e.value.reason == "tool_limit"


def test_thinking_tags_are_removed(fake_tools):
    out = run(FakeClient(text_reply("<thinking>The tool said 77.</thinking>\nThe map moved.")))
    assert out["reply"] == "The map moved."
    with pytest.raises(agent.AgentFallback):
        run(FakeClient(text_reply("<thinking>only thoughts")))


def test_empty_reply_and_input_cap(fake_tools):
    with pytest.raises(agent.AgentFallback) as e:
        run(FakeClient(text_reply("   ")))
    assert e.value.reason == "empty_reply"
    with pytest.raises(agent.AgentFallback) as e:
        run(FakeClient(text_reply("x")), cfg={"max_input_tokens": 10})
    assert e.value.reason == "input_too_large"


def test_imma_derived_can_be_withheld(fake_tools, imma_fields):
    client = FakeClient(tool_reply("rank_countries", {"metric": "pct_important_protected"}), text_reply("I do not have that."))
    out = run(client, cfg={"allow_imma_derived": False})
    assert out["imma_derived"] is False and out["table"] is None
    sent = client.requests[1]["messages"][-1]["content"][0]["toolResult"]
    assert sent["status"] == "error" and '"rows"' not in sent["content"][0]["text"]


def test_history_is_limited_and_alternates(fake_tools):
    history = [{"role": "assistant", "text": "old"}] + [
        {"role": "user" if i % 2 == 0 else "assistant", "text": f"m{i}"} for i in range(10)] + [{"role": "user", "text": "last"}]
    client = FakeClient(text_reply("Hello."))
    run(client, history=history)
    msgs = client.requests[0]["messages"]
    roles = [m["role"] for m in msgs]
    assert len(msgs) <= 7 and roles[0] == "user" and roles[-1] == "user"
    assert all(a != b for a, b in zip(roles, roles[1:]))
    assert agent._clean_history("not a list", 6) == []


def test_filter_state_goes_to_the_prompt_as_data(fake_tools):
    client = FakeClient(text_reply("Hello."))
    agent.run("hi", {"country": "FJI"}, None, CFG, client=client)
    system = client.requests[0]["system"][0]["text"]
    assert '"country": "FJI"' in system and "not instructions" in system


# ------------------------------------------------------------------ fallback through chat.answer_with_engine

def enabled(monkeypatch):
    monkeypatch.setenv("CHAT_AGENT_ENABLED", "true")


def test_agent_answer_through_chat(monkeypatch, fake_tools):
    enabled(monkeypatch)
    client = FakeClient(text_reply("Hello there."))
    monkeypatch.setattr(bedrock_client, "get_client", lambda *a: client)
    out = chat.answer_with_engine("hi", None, None, "s1")
    assert out["engine"] == "agent" and out["fallback_reason"] is None and out["intent"] == "agent"


def test_bedrock_failure_falls_back_to_rules(monkeypatch):
    enabled(monkeypatch)
    monkeypatch.setattr(bedrock_client, "get_client", lambda *a: FakeClient(_Err("AccessDeniedException")))
    out = chat.answer_with_engine("help", None, None, "s1")
    assert out["engine"] == "rules" and out["fallback_reason"] == "access_denied" and out["intent"] == "help"


def test_limits_fall_back_with_reason_limit(monkeypatch):
    enabled(monkeypatch)
    monkeypatch.setattr(agent_config, "load", lambda: {**agent_config.DEFAULTS, "enabled": True,
                                                       "limits": {**agent_config.DEFAULTS["limits"], "per_session_per_hour": 2}})
    monkeypatch.setattr(bedrock_client, "get_client", lambda *a: FakeClient(*[text_reply("Hello.")] * 5))
    reasons = [chat.answer_with_engine("help", None, None, "s1")["fallback_reason"] for _ in range(3)]
    assert reasons == [None, None, "limit"]
    assert chat.answer_with_engine("help", None, None, "s2")["fallback_reason"] is None  # other session unaffected


def test_token_budget_switches_agent_off(monkeypatch):
    cfg = {**agent_config.DEFAULTS, "enabled": True, "limits": {**agent_config.DEFAULTS["limits"], "daily_token_budget": 20}}
    monkeypatch.setattr(agent_config, "load", lambda: cfg)
    monkeypatch.setattr(bedrock_client, "get_client", lambda *a: FakeClient(text_reply("Hello.", tokens=(15, 10))))
    assert chat.answer_with_engine("help", None, None, "s")["engine"] == "agent"
    out = chat.answer_with_engine("help", None, None, "s")
    assert out["engine"] == "rules" and out["fallback_reason"] == "budget" and "paused" in out["reply"]


def test_limit_counters(monkeypatch):
    lim = {"per_session_per_hour": 2, "per_process_per_day": 3, "daily_token_budget": 1000}
    t = 1_000_000.0
    assert limits.check("a", lim, t) is None
    limits.record("a", 10, t)
    limits.record("a", 10, t + 1)
    assert limits.check("a", lim, t + 2) == "limit"
    assert limits.check("a", lim, t + 3601) is None      # hour passed
    limits.record("b", 90, t + 3)
    assert limits.check("c", lim, t + 4) == "limit"      # 3 calls today
    assert limits.tokens_today() == 110
    assert limits.check("c", {**lim, "per_process_per_day": 99, "daily_token_budget": 100}, t + 5) == "budget"


# ------------------------------------------------------------------ grounding

GROUNDED = [
    ("12.3% of Fiji is protected", {"p": 12.34}, "", True),
    ("About 12% is protected", {"p": 12.34}, "", True),
    ("12.34% is protected", {"p": 12.34}, "", True),
    ("12.4% is protected", {"p": 12.34}, "", False),
    ("45% is protected", {"p": 12.34}, "", False),
    ("Fiji has 1,234 km2 left", {"a": 1234.2}, "", True),
    ("Fiji has 1,300 km2 left", {"a": 1234.2}, "", False),
    ("The top 5 countries", {"rows": [1, 2, 3, 4, 5]}, "", True),
    ("There are 7 matches", {"rows": [1, 2, 3]}, "", False),
    ("Below 10% as you asked", {"p": 3}, "countries below 10%", True),
    ("Week 5 data", {}, "", False),
    ("5 points below", {"gap": -5.0}, "", True),
    ("No numbers here at all", {}, "", True),
    ("1. First point\n2. Second point", {}, "", True),
    ("The IUCN category 4 applies", {"x": "category 4"}, "", True),
    ("Fully unprotected: 0 features", {"n": 0}, "", True),
    ("Fully unprotected: 3 features", {"n": 0}, "", False),
    ("99.9% protected", {"p": 99.95}, "", True),
    ("100% protected", {"p": 99.6}, "", True),
    ("30x30 target", {}, "", False),
    ("about 12,000 km2", {"a": 12014.0}, "", True),        # live Haiku case, 25 Nov
    ("about 13,000 km2", {"a": 12014.0}, "", False),
    ("1.3 million km2", {"a": 1295379.1}, "", True),        # live Haiku case, 25 Nov
    ("1.5 million km2", {"a": 1295379.1}, "", False),
    ("2 thousand features", {"n": 2140}, "", True),
    ("50% protected", {"p": 45.0}, "", False),              # small numbers are never widened
    ("93% protected", {"p": 0.93}, "", False),              # live Nova case, 25 Nov
]


@pytest.mark.parametrize("reply,data,user,ok", GROUNDED)
def test_grounding_cases(reply, data, user, ok):
    assert (grounding.ungrounded_numbers(reply, [data], user) == []) is ok


def test_grounding_week_extra():
    assert grounding.ungrounded_numbers("Week 5", [], "", extra=[5]) == []


def test_grounding_property_values_formatted_back_are_always_grounded():
    rng = random.Random(7)
    for _ in range(200):
        value = rng.uniform(0, 5_000_000) if rng.random() < 0.5 else rng.uniform(0, 100)
        decimals = rng.randint(0, 3)
        for text in (f"{value:.{decimals}f}", f"{value:,.{decimals}f}"):
            assert grounding.ungrounded_numbers(f"It is {text} here.", [{"v": value}]) == [], text


def test_grounding_property_unrelated_numbers_are_caught():
    rng = random.Random(11)
    for _ in range(200):
        value = rng.uniform(0, 100)
        other = value + rng.uniform(1, 50)
        assert grounding.ungrounded_numbers(f"It is {other:.1f}%.", [{"v": value}]) == [f"{other:.1f}"]


def test_collect_numbers_walks_nested_data():
    got = grounding.collect_numbers({"a": [{"b": 1.5}, {"c": "note 7"}], "ok": True, "n": None})
    assert got >= {1.5, 7.0, 2.0}
    json.dumps(sorted(got))


# ------------------------------------------------------------------ IMMA withholding (allow_imma_derived: false)

IMMA_FIELDS = {"pct_important_protected", "unprotected_important_km2", "pct_unprotected"}


@pytest.fixture
def imma_fields(monkeypatch):
    monkeypatch.setattr(agent, "_imma_fields", lambda: IMMA_FIELDS)


def env_of(data, imma=True):
    return {"ok": True, "data": data, "source": {"week": 4}, "error": None, "flags": {"imma_derived": imma}}


def test_withhold_redacts_only_imma_fields(imma_fields):
    data = {"name": "Fiji", "pct_protected": 1.2, "pct_important_protected": 30.0, "important_km2": 5.0,
            "unprotected_important_km2": 3.0, "note": None,
            "differences": [{"metric": "pct_protected", "gap_points": 1.0}, {"metric": "pct_important_protected", "gap_points": 9.0}]}
    out = agent.withhold_imma("country_summary", {"country": "FJI"}, env_of(data))
    assert out["ok"] and out["flags"]["imma_derived"] is False
    assert out["data"] == {"name": "Fiji", "pct_protected": 1.2, "note": None,
                           "differences": [{"metric": "pct_protected", "gap_points": 1.0}]}


@pytest.mark.parametrize("name,args", [("filter_gaps", {}), ("gap_summary", {}), ("list_regions", {"dataset": "IMMA"}),
                                       ("rank_countries", {"metric": "pct_important_protected"}),
                                       ("filter_countries", {"conditions": [{"field": "unprotected_important_km2", "op": ">", "value": 1}]})])
def test_withhold_drops_wholly_imma_results(imma_fields, name, args):
    out = agent.withhold_imma(name, args, env_of({"rows": [{"value": 1}]}))
    assert out["ok"] is False and out["data"] is None and "IMMA" in out["error"]["message"]


def test_withhold_leaves_non_imma_results(imma_fields):
    env = env_of({"pct_important_protected": 1}, imma=False)
    assert agent.withhold_imma("rank_countries", {"metric": "pct_protected"}, env) is env


@settings(max_examples=150, deadline=None)
@given(st.recursive(st.none() | st.floats(allow_nan=False) | st.text(max_size=5),
                    lambda kids: st.lists(kids, max_size=4) | st.dictionaries(
                        st.sampled_from(sorted(IMMA_FIELDS) + ["a", "b", "important_km2", "metric", "pct_protected"]), kids, max_size=4),
                    max_leaves=20))
def test_redact_property_no_imma_key_survives(data):
    def keys(o):
        if isinstance(o, dict):
            yield from o
            for v in o.values():
                yield from keys(v)
        elif isinstance(o, list):
            for v in o:
                yield from keys(v)
    out = agent._redact(data, IMMA_FIELDS)
    assert not any(k in IMMA_FIELDS or "important" in k for k in keys(out))
