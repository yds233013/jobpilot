"""LLM layer: request shape, typed retries, tracing, cost, record/replay. No network."""

import json
import stat

import anthropic
import httpx2
import pytest
from phase2_helpers import ScriptedTransport, json_response, make_cfg, response

from jobpilot import llm as llm_mod
from jobpilot.agent.store import Store
from jobpilot.errors import CassetteMissError, LLMError, LLMUnavailableError
from jobpilot.llm import LLMClient, RoleConfig, cost_usd, default_roles, request_hash
from jobpilot.tracker.repo import Tracker

REQ = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def api_error(cls, status, headers=None):
    resp = httpx2.Response(status, headers=headers or {}, request=REQ)
    return cls("boom", response=resp, body=None)


@pytest.fixture
def store(tmp_path):
    return Store(Tracker.open(tmp_path / "t.db").conn)


def client(*items, store=None, sleeps=None, **kw):
    t = ScriptedTransport(*items)
    sleeps = sleeps if sleeps is not None else []
    c = LLMClient(default_roles(make_cfg()), transport=t, tracer=store, sleep=sleeps.append,
                  run_id="run1", **kw)  # fmt: skip
    return c, t


def call(c, **kw):
    return c.complete("triage", step="s1", system_prompt="SYS",
                      messages=[{"role": "user", "content": "hi"}], **kw)  # fmt: skip


def test_roles_from_config():
    roles = default_roles(make_cfg())
    assert roles["triage"].model == "claude-sonnet-5-5" and roles["triage"].effort == "low"
    assert roles["agent"].model == "claude-opus-5-5" and roles["agent"].effort == "medium"
    assert "judge" in roles


def test_request_shape_follows_current_api():
    c, t = client(json_response({"a": 1}))
    schema = {"type": "object", "properties": {}, "additionalProperties": False}
    call(c, output_schema=schema)
    req = t.requests[0]
    assert "thinking" not in req  # adaptive by default; budget/disabled are 400s
    assert req["output_config"] == {
        "effort": "low", "format": {"type": "json_schema", "schema": schema}
    }  # fmt: skip
    assert "output_format" not in req and "tools" not in req and "tool_choice" not in req
    assert req["system"] == [
        {"type": "text", "text": "SYS", "cache_control": {"type": "ephemeral"}}
    ]
    assert req["model"] == "claude-sonnet-5-5"


def test_tools_use_auto_choice_and_tail_cache():
    c, t = client(response([{"type": "text", "text": "ok"}]))
    c.complete("agent", step="a", system_prompt="S", messages=[{"role": "user", "content": "x"}],
               tools=[{"name": "finish", "input_schema": {}}], cache_tail=True)  # fmt: skip
    req = t.requests[0]
    assert req["tool_choice"] == {"type": "auto"}
    assert req["cache_control"] == {"type": "ephemeral"}
    assert req["output_config"] == {"effort": "medium"}


def test_cost_table():
    assert cost_usd("claude-opus-5-5", {"input_tokens": 1_000_000}) == 4.0
    assert cost_usd("claude-opus-5-5", {"output_tokens": 1_000_000}) == 20.0
    assert (
        cost_usd("claude-sonnet-5-5", {"input_tokens": 1_000_000, "output_tokens": 1_000_000})
        == 12.0
    )
    assert cost_usd("claude-haiku-5-5", {"input_tokens": 2_000_000}) == 0.2
    # cache reads 0.1x input, 5-minute cache writes 1.25x input
    assert cost_usd("claude-sonnet-5-5", {"cache_read_input_tokens": 1_000_000}) == 0.2
    assert cost_usd("claude-sonnet-5-5", {"cache_creation_input_tokens": 1_000_000}) == 2.5
    assert cost_usd("claude-opus-5-5-20261001", {"input_tokens": 1_000_000}) == 4.0
    assert cost_usd("some-other-model", {"input_tokens": 10}) == 0.0


def test_every_call_is_traced_with_tokens_and_cost(store):
    c, _ = client(json_response({"a": 1}, inp=1000, out=500, cache_read=2000), store=store)
    r = call(c)
    rows = store.llm_calls("run1")
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == r.call_id and row["step"] == "s1" and row["role"] == "triage"
    assert (row["input_tokens"], row["output_tokens"], row["cache_read_tokens"]) == (
        1000,
        500,
        2000,
    )
    expected = (1000 * 2 + 500 * 10 + 2000 * 0.2) / 1e6
    assert row["cost_usd"] == pytest.approx(expected) == pytest.approx(r.cost_usd)
    assert row["request_hash"] == r.request_hash and len(row["request_hash"]) == 64
    assert json.loads(row["response_json"])["content"][1]["type"] == "text"
    assert row["stop_reason"] == "end_turn" and row["mode"] == "live"
    assert store.run_cost("run1") == pytest.approx(expected)
    assert c.total_cost == pytest.approx(expected)


def test_rate_limit_honours_retry_after_then_succeeds(store):
    sleeps = []
    c, t = client(api_error(anthropic.RateLimitError, 429, {"retry-after": "7"}),
                  json_response({"ok": True}), store=store, sleeps=sleeps)  # fmt: skip
    r = call(c)
    assert json.loads(r.text) == {"ok": True}
    assert sleeps == [7.0]
    rows = store.llm_calls("run1")
    assert [row["attempt"] for row in rows] == [1, 2]
    assert "RateLimitError" in rows[0]["error"] and rows[1]["error"] is None


def test_server_errors_retry_with_backoff():
    sleeps = []
    c, _ = client(api_error(anthropic.InternalServerError, 500),
                  api_error(anthropic.APIStatusError, 529), json_response({}),
                  sleeps=sleeps)  # fmt: skip
    call(c)
    assert len(sleeps) == 2 and all(0 < s <= 60 for s in sleeps)


def test_connection_errors_retry():
    c, _ = client(anthropic.APIConnectionError(request=REQ), json_response({}))
    call(c)


def test_bad_request_is_not_retried():
    sleeps = []
    c, t = client(api_error(anthropic.BadRequestError, 400), sleeps=sleeps)
    with pytest.raises(LLMError) as e:
        call(c)
    assert not e.value.retryable and sleeps == [] and len(t.requests) == 1


@pytest.mark.parametrize(
    "cls,status", [(anthropic.RateLimitError, 429), (anthropic.APIStatusError, 529),
                   (anthropic.InternalServerError, 500)]
)  # fmt: skip
def test_outage_that_outlasts_retries_makes_the_llm_unavailable(cls, status):
    c, t = client(*[api_error(cls, status)] * 3, max_retries=2)
    with pytest.raises(LLMUnavailableError):
        call(c)
    assert len(t.requests) == 3


def test_connection_failure_that_outlasts_retries_is_unavailable():
    c, _ = client(*[anthropic.APIConnectionError(request=REQ)] * 2, max_retries=1)
    with pytest.raises(LLMUnavailableError):
        call(c)


def billing(status, message, err_type="invalid_request_error", cls=anthropic.APIStatusError):
    resp = httpx2.Response(status, request=REQ)
    body = {"type": "error", "error": {"type": err_type, "message": message}}
    return cls(message, response=resp, body=body)


@pytest.mark.parametrize("exc", [
    billing(402, "Payment required"),
    billing(400, "Your credit balance is too low to access the Anthropic API.",
            cls=anthropic.BadRequestError),
    billing(400, "billing problem", err_type="billing_error", cls=anthropic.BadRequestError),
    billing(403, "no", err_type="billing_error", cls=anthropic.PermissionDeniedError),
])  # fmt: skip
def test_billing_errors_are_fatal_and_never_retried(exc):
    sleeps = []
    c, t = client(exc, sleeps=sleeps)
    with pytest.raises(LLMUnavailableError):
        call(c)
    assert len(t.requests) == 1 and sleeps == []


@pytest.mark.parametrize("cls,status", [
    (anthropic.AuthenticationError, 401), (anthropic.PermissionDeniedError, 403),
    (anthropic.NotFoundError, 404),
])  # fmt: skip
def test_auth_and_model_errors_make_the_llm_unavailable(cls, status):
    c, t = client(api_error(cls, status))
    with pytest.raises(LLMUnavailableError):
        call(c)
    assert len(t.requests) == 1


def test_missing_client_is_unavailable(monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("no API key")

    monkeypatch.setattr(llm_mod, "anthropic_transport", broken)
    c = LLMClient(default_roles(make_cfg()))
    with pytest.raises(LLMUnavailableError):
        call(c)


def test_record_then_replay_offline(tmp_path):
    cassettes = tmp_path / "cassettes"
    rec, t = client(json_response({"label": "x"}), mode="record", cassette_dir=cassettes)
    first = call(rec)
    files = list(cassettes.iterdir())
    assert len(files) == 1 and files[0].stem == first.request_hash
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert stat.S_IMODE(cassettes.stat().st_mode) == 0o700

    def never(req):
        raise AssertionError("replay must not call the transport")

    rep = LLMClient(default_roles(make_cfg()), mode="replay", cassette_dir=cassettes,
                    transport=never)  # fmt: skip
    again = call(rep)
    assert again.text == first.text and again.content == first.content
    with pytest.raises(CassetteMissError):
        rep.complete("triage", step="s2", system_prompt="DIFFERENT",
                     messages=[{"role": "user", "content": "hi"}])  # fmt: skip


def test_request_hash_is_canonical():
    assert request_hash({"a": 1, "b": [1, 2]}) == request_hash({"b": [1, 2], "a": 1})
    assert request_hash({"a": 1}) != request_hash({"a": 2})


def test_modes_need_cassette_dir():
    roles = {"triage": RoleConfig("claude-sonnet-5-5", "low", 100)}
    with pytest.raises(ValueError):
        LLMClient(roles, mode="replay")
    with pytest.raises(ValueError):
        LLMClient(roles, mode="nonsense")
