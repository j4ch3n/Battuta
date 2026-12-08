from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError, URLError

import pytest


ROOT = Path(__file__).resolve().parents[2] / "drills"


def load(name):
    path = ROOT / name / "drill.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Context:
    def __init__(self, decisions=(True, True)):
        self.decisions = iter(decisions)
        self.snapshots = []

    async def decide(self, question, *, true_when, false_when, data):
        self.snapshots.append(data)
        result = next(self.decisions)
        if isinstance(result, Exception):
            raise result
        return SimpleNamespace(notify=result)


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("SPARK_LOCAL_TOKEN", "test-secret")
    state = {
        "turns": [{"role": "owner", "text": "hello", "cursor": "old"}],
        "lastOwnerCursor": "old",
        "idleMinutes": 360,
        "hasUnprocessed": True,
        "unprocessedTruncated": False,
        "workerRunning": False,
    }
    calls = []

    class Response:
        def __init__(self, body, status=200):
            self.body, self.status = body, status

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self):
            return json.dumps(self.body).encode()

    class Opener:
        def open(self, request, timeout):
            assert timeout <= 5
            assert request.get_header("Authorization") == "Bearer test-secret"
            calls.append((request.full_url.rsplit("/", 1)[-1], json.loads(request.data) if request.data else None))
            return Response(state if request.data is None else {}, 200 if request.full_url.endswith("/ack") else 202)

    import urllib.request
    monkeypatch.setattr(urllib.request, "build_opener", lambda *args: Opener())
    return state, calls


@pytest.mark.parametrize("change", [
    {"idleMinutes": 14}, {"idleMinutes": None}, {"hasUnprocessed": False},
    {"workerRunning": True}, {"unprocessedTruncated": True},
])
async def test_triage_gates_before_decisions(api, change):
    state, calls = api
    state.update(change)
    ctx = Context()
    result = await load("spark-triage").invoke(ctx, {})
    assert result["notify"] is False
    assert not ctx.snapshots
    assert len(calls) == 1


async def test_triage_combines_decisions_on_same_snapshot(api):
    state, calls = api
    ctx = Context()
    result = await load("spark-triage").invoke(ctx, {})
    assert result["notify"] is False
    assert ctx.snapshots == [state, state]
    assert calls[-1] == ("trigger", {"mode": "triage", "observedCursor": "old", "categories": ["curiosity_seed", "follow_up"]})


@pytest.mark.parametrize("decisions,expected", [((True, False), ["curiosity_seed"]), ((False, True), ["follow_up"])])
async def test_triage_selects_each_category(api, decisions, expected):
    _, calls = api
    await load("spark-triage").invoke(Context(decisions), {})
    assert calls[-1][1]["categories"] == expected


async def test_negative_decisions_ack_only_observed_cursor(api):
    state, calls = api
    ctx = Context((False, False))
    await load("spark-triage").invoke(ctx, {})
    assert calls[-1] == ("ack", {"cursor": "old"})


@pytest.mark.parametrize("decisions", [(RuntimeError(),), (True, RuntimeError())])
async def test_decision_failure_does_not_ack(api, decisions):
    _, calls = api
    result = await load("spark-triage").invoke(Context(decisions), {})
    assert result == {"status": "ok", "notify": False}
    assert len(calls) == 1


@pytest.mark.parametrize("failure", [409, 401, 500, "timeout"])
@pytest.mark.parametrize("drill", ["spark-triage", "spark-explore"])
async def test_trigger_failure_never_acknowledges(api, monkeypatch, failure, drill):
    import urllib.request
    _, calls = api
    original = urllib.request.build_opener

    class FailingOpener:
        def open(self, request, timeout):
            if request.full_url.endswith("/trigger"):
                calls.append(("trigger", json.loads(request.data)))
                if failure == "timeout":
                    raise URLError("timeout")
                raise HTTPError(request.full_url, failure, "error", {}, None)
            return original().open(request, timeout)

    monkeypatch.setattr(urllib.request, "build_opener", lambda *args: FailingOpener())
    result = await load(drill).invoke(Context(), {})
    assert result["notify"] is False
    assert result["status"] == "ok"
    assert not any(path == "ack" for path, _ in calls)


async def test_new_chat_during_decisions_is_not_acknowledged(api):
    state, calls = api

    class NewChat(Context):
        async def decide(self, *args, **kwargs):
            result = await super().decide(*args, **kwargs)
            if len(self.snapshots) == 1:
                state["lastOwnerCursor"] = "new"
            return result

    await load("spark-triage").invoke(NewChat((False, False)), {})
    assert calls[-1] == ("ack", {"cursor": "old"})


@pytest.mark.parametrize("drill", ["spark-triage", "spark-explore"])
async def test_state_timeout_is_silent(api, monkeypatch, drill):
    import urllib.request

    class TimedOut:
        def open(self, request, timeout):
            raise TimeoutError()

    monkeypatch.setattr(urllib.request, "build_opener", lambda *args: TimedOut())
    result = await load(drill).invoke(Context(), {})
    assert result["notify"] is False
    assert result["status"] == "ok"
    assert api[1] == []


@pytest.mark.parametrize("idle,busy,trigger", [(359, False, False), (None, False, False), (360, True, False), (360, False, True)])
async def test_explore_gate(api, idle, busy, trigger):
    state, calls = api
    state.update(idleMinutes=idle, workerRunning=busy)
    result = await load("spark-explore").invoke(Context(), {})
    assert result["notify"] is False
    assert (len(calls) == 2) is trigger
    if trigger:
        assert calls[-1] == ("trigger", {"mode": "explore", "observedCursor": "old"})
