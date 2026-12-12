import json
import os
from pathlib import Path
from unittest import mock

import pytest
from agent_memory.core import reasoning, sessions
from agent_memory.core.errors import FieldError, ValidationError
from agent_memory.core.watermark import Watermark
from memory.archive import ingest
from memory import dream as dream_module
from memory.dream import DreamState, distill_backlog, run_dream
from memory.ephemeral import EphemeralStore
from memory.manage import BattutaManage
from memory.overview import active_overviews
from memory.reads import Reads
from memory.search import Search
from helpers import SnippetEmbedder, entity, make_store


def upload(store, *lines):
    body = "\n".join(json.dumps({"entry_id": f"e-{abs(hash(text))}", "conversation_id": "c1", "speaker": speaker, "text": text,
                                 "timestamp": f"2026-11-26T09:0{index}:00+00:00"}) for index, (speaker, text) in enumerate(lines))
    ingest(store, body.encode())


class StubDistiller:
    """Answers the library's text protocol with prepared operations, like a model would."""

    def __init__(self, *operations):
        self.operations = list(operations)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return "\n".join(json.dumps({"op": "new", **operation}) for operation in self.operations)


class StubOverview:
    def __init__(self):
        self.projects = []

    def __call__(self, prompt):
        project = prompt.split('("', 1)[1].split('")', 1)[0]
        self.projects.append(project)
        memories = prompt.split("## Memories", 1)[1].strip()
        return json.dumps({"abstract": f"{project} line", "body": f"Digest of {project}:\n{memories}"})


def no_review(_prompt):
    return ""


@pytest.fixture
def dream_store(tmp_path):
    return make_store(tmp_path, distill_view=True)


@pytest.fixture
def state(dream_store):
    state = DreamState(dream_store.root)
    state.start(os.getpid())
    return state


def dream(store, state, distiller, overview, today="2026-11-26"):
    return run_dream(store, state, write_reasoner=distiller, manage_reasoner=no_review, ask=overview,
                     catalog=lambda: ["battuta", "mocktest"], today=today)


def test_dream_distills_backlog_and_writes_overview(dream_store, state):
    store = dream_store
    upload(store, ("owner", "I'm Jason, CEO of Fiscum"), ("owner", "MockTest's client is Acme Ltd"), ("cos", "Noted."))
    distiller = StubDistiller(
        {"type": "profile", "fields": {"project": "global", "subject": "name"}, "abstract": "The owner is Jason, CEO of Fiscum", "body": "Jason is CEO of Fiscum."},
        {"type": "entity", "fields": {"project": "mocktest", "subject": "acme-ltd"}, "abstract": "Acme Ltd is the MockTest client", "body": "Client."})
    overview = StubOverview()
    report = dream(store, state, distiller, overview)
    names = {record.path.relative_to(store.root).as_posix() for record in store.records()}
    assert {"profile/global/global-profile-name.md", "entity/mocktest/mocktest-entity-acme-ltd.md",
            "overview/global/global-overview-2026-11-26.md", "overview/mocktest/mocktest-overview-2026-11-26.md"} <= names
    assert sorted(report["overviews"]) == ["global", "mocktest"]
    assert report["housekeeping"] == {"obsolete": 0, "deleted": 0, "purged": [], "dangling_links": []}
    assert "CEO of Fiscum" in Reads(store).profile()["body"]
    assert Watermark(store.layout).read("cos-2026-11-26").backlog() == 0
    assert state.read()["status"] == "succeeded"
    assert state.read()["last_success_at"] is not None


def test_dream_clears_ephemeral_after_success_without_distilling_page(dream_store, state):
    ephemeral = EphemeralStore(dream_store.root.parent / "ephemeral", SnippetEmbedder())
    ephemeral.put({"kind": "web", "source": {"url": "https://example.org/", "title": "source"},
                   "content": "private page body", "producer": "cos"})
    prompts = []
    def reasoner(prompt):
        prompts.append(prompt)
        return ""
    run_dream(dream_store, state, write_reasoner=reasoner, manage_reasoner=reasoner, ask=reasoner,
              catalog=lambda: [], ephemeral=ephemeral)
    assert ephemeral.find(["private"], limit=8, floor=0.0) == []
    assert all("private page body" not in prompt for prompt in prompts)
    assert state.read()["status"] == "succeeded"


def test_cleanup_warning_does_not_overwrite_newer_dream(dream_store, state):
    class SwitchedDream:
        def clear_after_dream(self, dream_state, report):
            dream_state.finish(True, report=report)
            dream_state.start(os.getpid() + 1)
            return False

    report = run_dream(dream_store, state, write_reasoner=no_review, manage_reasoner=no_review, ask=no_review,
                       catalog=lambda: [], ephemeral=SwitchedDream())
    assert report["warnings"]
    assert state._load()["status"] == "running"


def test_second_dream_supersedes_previous_overview_and_skips_unchanged(dream_store, state):
    store = dream_store
    upload(store, ("owner", "MockTest's client is Acme Ltd"))
    dream(store, state, StubDistiller({"type": "entity", "fields": {"project": "mocktest", "subject": "acme-ltd"}, "abstract": "Acme Ltd is the MockTest client"}), StubOverview())
    state.start(os.getpid())
    upload(store, ("owner", "MockTest now launches on 2027-04-15"))
    overview = StubOverview()
    dream(store, state, StubDistiller({"type": "fact", "fields": {"project": "mocktest", "subject": "launch-date"}, "abstract": "MockTest launches on 2027-04-15"}), overview, today="2026-11-27")
    assert overview.projects == ["mocktest"]
    current = active_overviews(store, "mocktest")
    assert [record.name for record in current] == ["mocktest-overview-2026-11-27"]
    old = store.find("mocktest-overview-2026-11-26")
    assert not old.is_active()
    assert old.superseded_by == "mocktest-overview-2026-11-27"


def test_same_day_dreams_give_each_overview_its_own_name_and_file(dream_store, state):
    store = dream_store
    for index, text in enumerate(("MockTest's client is Acme Ltd", "MockTest now launches on 2027-04-15")):
        state.start(os.getpid())
        upload(store, ("owner", text))
        dream(store, state, StubDistiller({"type": "fact", "fields": {"project": "mocktest", "subject": f"fact-{index}"}, "abstract": text}), StubOverview())
    current = active_overviews(store, "mocktest")
    assert [record.name for record in current] == ["mocktest-overview-2026-11-26-2"]
    assert current[0].path.stem == current[0].name
    assert store.find("mocktest-overview-2026-11-26").superseded_by == "mocktest-overview-2026-11-26-2"


def test_unchanged_store_makes_no_overview_call(dream_store, state):
    overview = StubOverview()
    dream(dream_store, state, StubDistiller(), overview)
    assert overview.projects == []


def test_distill_failure_keeps_watermark_and_records_failed_step(dream_store, state):
    upload(dream_store, ("owner", "MockTest's client is Acme Ltd"))

    def broken(_prompt):
        raise RuntimeError("host unavailable")

    with pytest.raises(RuntimeError, match="host unavailable"):
        dream(dream_store, state, broken, StubOverview())
    current = state.read()
    assert (current["status"], current["report"]["failed_step"]) == ("failed", "distill")
    assert Watermark(dream_store.layout).read("cos-2026-11-26").backlog() == 1


def test_recall_cooccurrence_links_stay_within_one_project(store):
    for project, subject in (("battuta", "acme"), ("mocktest", "acme"), ("mocktest", "invoices")):
        store.record(**entity(project, subject, f"Acme Ltd invoices for {project} {subject}"))
    with store.overview_writes():
        store.record(type="overview", fields={"project": "mocktest", "subject": "2026-11-26"}, abstract="Acme Ltd invoices digest", body="Acme Ltd invoices")
    for _ in range(3):
        Search(Reads(store)).search({"intent": "Acme Ltd invoices", "queries": ["Acme Ltd invoices"]})
    BattutaManage(store).sleep(reasoner=no_review)
    links = {record.name: set(record.links) for record in store.records()}
    assert links["mocktest-entity-acme"] == {"mocktest-entity-invoices"}
    assert links["battuta-entity-acme"] == set()
    assert links["mocktest-overview-2026-11-26"] == set()


def test_filters_cross_project_and_overview_proposals(store):
    store.record(**entity("battuta", "acme", "Acme Ltd is the client paying monthly invoices"))
    store.record(**entity("mocktest", "acme", "Acme Ltd is the client paying monthly invoices"))
    assert BattutaManage(store).proposals() == []
    store.record(**entity("battuta", "acme-ltd", "Acme Ltd is the client paying monthly invoices"))
    kinds = [(proposal.kind, sorted(proposal.targets)) for proposal in BattutaManage(store).proposals()]
    assert (reasoning.PROPOSAL_SUPERSEDE, ["battuta-entity-acme", "battuta-entity-acme-ltd"]) in kinds
    with store.overview_writes():
        store.record(type="overview", fields={"project": "battuta", "subject": "2026-11-26"}, abstract="x", body="Acme Ltd is the client paying monthly invoices")
    assert all("battuta-overview-2026-11-26" not in proposal.targets for proposal in BattutaManage(store).proposals())


TRIGGER = ("[Scheduled task battuta-memory-dream fired]\nName: Nightly memory dream\nAction: prompt\nType: cron\n"
           "Schedule: 0 3 * * *\nScheduled for: 2026-11-29T03:00:00.000Z\n\nRun the memory dream now.")


def archive(store, key, rows):
    """Write archived rows directly, as an archive from before the ingest filter would hold them."""
    path = sessions.session_path(store.layout, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps({"index": index, "role": role, "text": text, "at": "2026-11-29T09:00:00+00:00"}) + "\n"
                            for index, (role, text) in enumerate(rows)), encoding="utf-8")
    Watermark(store.layout).advance(key, len(rows), source="battuta-archive")


class FakeDistill:
    """Records what reaches the core's distill and settles each call like one core batch would."""

    def __init__(self, failures=None):
        self.calls = {}
        self.failures = failures or {}

    def __call__(self, store, key, messages, ask):
        self.calls[key] = [(message.index, message.role, message.text) for message in messages]
        if key in self.failures:
            raise self.failures[key]
        Watermark(store.layout).settle(key, messages[-1].index + 1)
        return mock.Mock(as_dict=lambda: {"session": key, "batches": [], "consumed": len(messages)})


@pytest.fixture
def fake_distill(monkeypatch):
    def install(failures=None):
        fake = FakeDistill(failures)
        monkeypatch.setattr(dream_module, "distill", fake)
        return fake
    return install


def marks(store, key):
    mark = Watermark(store.layout).read(key)
    return mark.consumed, mark.distilled, mark.backlog()


def test_trailing_trigger_is_not_distilled_and_backlog_clears(dream_store, fake_distill):
    rows = [("user" if index % 2 == 0 else "assistant", f"message {index}") for index in range(13)] + [("user", TRIGGER)]
    archive(dream_store, "cos-2026-11-29", rows)
    fake = fake_distill()
    distill_backlog(dream_store, no_review)
    assert [index for index, _, _ in fake.calls["cos-2026-11-29"]] == list(range(13))
    assert all(TRIGGER not in text for _, _, text in fake.calls["cos-2026-11-29"])
    assert marks(dream_store, "cos-2026-11-29") == (14, 14, 0)
    fake.calls.clear()
    distill_backlog(dream_store, no_review)
    assert fake.calls == {}


def test_middle_trigger_is_excluded_and_watermark_reaches_the_end(dream_store, fake_distill):
    archive(dream_store, "cos-2026-11-29", [("user", "before"), ("user", TRIGGER), ("assistant", "after")])
    fake = fake_distill()
    distill_backlog(dream_store, no_review)
    assert [index for index, _, _ in fake.calls["cos-2026-11-29"]] == [0, 2]
    assert marks(dream_store, "cos-2026-11-29") == (3, 3, 0)


def test_trigger_only_archive_settles_without_distill(dream_store, fake_distill):
    archive(dream_store, "cos-2026-11-29", [("user", TRIGGER)])
    fake = fake_distill()
    assert distill_backlog(dream_store, no_review) == ({}, {})
    assert fake.calls == {}
    assert marks(dream_store, "cos-2026-11-29") == (1, 1, 0)


def test_assistant_row_with_trigger_text_is_still_distilled(dream_store, fake_distill):
    archive(dream_store, "cos-2026-11-29", [("user", "hello"), ("assistant", TRIGGER)])
    fake = fake_distill()
    distill_backlog(dream_store, no_review)
    assert fake.calls["cos-2026-11-29"] == [(0, "user", "hello"), (1, "assistant", TRIGGER)]


EMPTY = ValidationError([FieldError("response", "executor submitted no operations")])


@pytest.fixture
def spies(monkeypatch):
    calls = []
    for name in ("refresh_overviews", "purge_retired"):
        original = getattr(dream_module, name)
        monkeypatch.setattr(dream_module, name, lambda *args, _o=original, _n=name, **kwargs: calls.append(_n) or _o(*args, **kwargs))
    sleep = BattutaManage.sleep
    monkeypatch.setattr(BattutaManage, "sleep", lambda self, *args, **kwargs: calls.append("sleep") or sleep(self, *args, **kwargs))
    return calls


def test_empty_submission_skips_the_session_and_the_dream_continues(dream_store, state, fake_distill, spies):
    archive(dream_store, "cos-2026-11-28", [("user", "a1"), ("assistant", "a2"), ("user", TRIGGER)])
    archive(dream_store, "cos-2026-11-29", [("user", "b1"), ("user", TRIGGER), ("assistant", "b2")])
    fake = fake_distill({"cos-2026-11-28": EMPTY})
    report = dream(dream_store, state, no_review, StubOverview(), today="2026-11-29")
    assert set(fake.calls) == {"cos-2026-11-28", "cos-2026-11-29"}
    assert spies == ["sleep", "refresh_overviews", "purge_retired"]
    assert marks(dream_store, "cos-2026-11-28") == (3, 0, 3)
    assert marks(dream_store, "cos-2026-11-29") == (3, 3, 0)
    assert report["distill_skipped"] == {"cos-2026-11-28": {"error": str(EMPTY), "distilled": 0}}
    assert len(report["warnings"]) == 1 and "cos-2026-11-28" in report["warnings"][0]
    assert list(report["distill"]) == ["cos-2026-11-29"]
    current = state.read()
    assert current["status"] == "succeeded"
    assert current["report"]["distill_skipped"] == report["distill_skipped"]
    section = Path(report["consolidate"]["report"]).read_text(encoding="utf-8").split("## distill skipped\n\n", 1)[1]
    assert section.splitlines()[0] == f"- cos-2026-11-28: {EMPTY} (distilled 0 of 3)"
    # The skipped session retries on the next dream.
    fake.calls.clear()
    dream(dream_store, state, no_review, StubOverview(), today="2026-11-29")
    assert set(fake.calls) == {"cos-2026-11-28"}


def test_clean_dream_reports_no_skipped_sessions(dream_store, state, fake_distill):
    archive(dream_store, "cos-2026-11-29", [("user", "b1")])
    fake_distill()
    report = dream(dream_store, state, no_review, StubOverview(), today="2026-11-29")
    assert "distill_skipped" not in report and "warnings" not in report
    text = Path(report["consolidate"]["report"]).read_text(encoding="utf-8")
    assert "## distill skipped\n\n- none\n" in text


@pytest.mark.parametrize("error", [
    ValidationError([FieldError("response", "executor returned no final operations")]),
    ValidationError([FieldError("rounds", "executor exhausted rounds without final operations")]),
    ValidationError([FieldError("response", "executor submitted no operations"), FieldError("rounds", "exhausted")]),
    RuntimeError("host unavailable"),
], ids=["no-final-operations", "rounds", "empty-plus-other", "runtime-error"])
def test_other_distill_errors_still_fail_the_dream(dream_store, state, fake_distill, error):
    archive(dream_store, "cos-2026-11-28", [("user", "a1")])
    archive(dream_store, "cos-2026-11-29", [("user", "b1")])
    fake_distill({"cos-2026-11-28": error})
    with pytest.raises(type(error)) as raised:
        dream(dream_store, state, no_review, StubOverview(), today="2026-11-29")
    assert raised.value is error
    current = state.read()
    assert (current["status"], current["report"]["failed_step"]) == ("failed", "distill")
    assert marks(dream_store, "cos-2026-11-28") == (1, 0, 1)
