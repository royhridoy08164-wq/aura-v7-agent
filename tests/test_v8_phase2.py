"""v8.0 phase 2 — multi-step automation with alternatives, the job ledger
(kাজের খতিয়ান, survives restarts), and the browser workspace verbs.

Deterministic throughout: temp SQLite stores, fake executors, fake tab
backends. The Windows-only Playwright paths stay out of these tests exactly
like the rest of the suite (their shapes are verified here via fakes).
"""
from __future__ import annotations

import json
import pathlib
import sqlite3
import sys
import types

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "runtime"))

from myagent.errors import AuraError, Code                                  # noqa: E402
from myagent.orchestration.alternatives import (                           # noqa: E402
    AltStep, alternatives_for, resolve_chain)
from myagent.orchestration.jobs import JobLedger                           # noqa: E402
from myagent.providers.router import GOLDEN_RULE_WORKFLOW                  # noqa: E402
from myagent.storage.db import Store                                       # noqa: E402
from myagent.tools.executor import (_browser_history, _get_job, _list_jobs, # noqa: E402
                                    _navigate_tab, _resume_job)
from myagent.tools.history import BrowserHistory                           # noqa: E402
from myagent.tools.tabview import TabView                                  # noqa: E402


# ------------------------------------------------------------- alternatives

def test_alternatives_table_is_bounded_and_honest():
    chains = alternatives_for("click_element", {"name": "Wi-Fi", "window": "Settings"})
    assert len(chains) == 1 and len(chains[0]) == 2
    assert chains[0][0].verb == "find_on_screen" and chains[0][1].use_found_rect
    yt = alternatives_for("play_youtube", {"query": "রূপসাগর"})
    assert yt[0][0].verb == "open_url" and "youtube.com/results" in yt[0][0].args["url"]
    nav = alternatives_for("navigate_tab", {"url": "https://example.com/"})
    assert nav[0][0] == AltStep("open_url", {"url": "https://example.com/"}) or nav[0][0].verb == "open_url"
    wifi = alternatives_for("set_wifi_state", {"state": "on"})
    assert wifi[0][0].verb == "open_windows_settings" and wifi[0][0].args == {"page": "network"}
    assert alternatives_for("set_brightness", {"percent": 50}) == []     # no honest detour
    assert alternatives_for("click_element", {}) == []                    # name required


def test_resolve_chain_clicks_only_a_rect_that_was_actually_found():
    chain = alternatives_for("click_element", {"name": "OK"})[0]
    prior = {"data": {"found": True, "candidates": [{"rect": [10, 20, 30, 40]}]}}
    steps = []
    for one in chain:
        steps += resolve_chain([one], prior)
        prior = {"data": {"found": True, "candidates": [{"rect": [10, 20, 30, 40]}]}}
    assert steps[0] == ("find_on_screen", {"query": "OK"})
    assert steps[1] == ("click_at", {"window": "", "x": 20, "y": 30})     # rect centre
    # nothing found → the click does not exist: no guessing
    assert resolve_chain([chain[1]], {"data": {"found": False, "candidates": []}}) == []


# ------------------------------------------------------------------- ledger

@pytest.fixture()
def ledger(tmp_path):
    return JobLedger(conn=Store(tmp_path / "aura.db").conn)


PLAN = {"provider": "test", "steps": [
    {"verb": "open_url", "args": {"url": "https://example.com/"}, "why": "open",
     "verdict": "ALLOW", "riskClass": "R1"},
    {"verb": "send_message", "args": {}, "why": "risky", "verdict": "CONFIRM", "riskClass": "R4"},
    {"verb": "take_screenshot", "args": {}, "why": "look", "verdict": "ALLOW", "riskClass": "R0"},
]}


def test_ledger_writes_an_account_that_survives_reopen(tmp_path):
    led = JobLedger(conn=Store(tmp_path / "aura.db").conn)
    led.upsert("job-1", state="executing", plan=PLAN, started_at=1.0)
    led.mark_step("job-1", 0, "ok")
    # a brand-new connection over the same file = the "PC restarted" case
    led2 = JobLedger(conn=Store(tmp_path / "aura.db").conn)
    job = led2.get_job("job-1")
    assert job["found"] is True and job["steps"][0]["status"] == "ok"
    jobs = led2.list_jobs(limit=10)
    assert jobs["count"] == 1 and jobs["jobs"][0]["done"] == 1 and jobs["jobs"][0]["steps"] == 3


def test_remaining_steps_skips_done_and_approval_steps(ledger):
    ledger.upsert("job-2", state="failed", plan=PLAN, started_at=1.0, error_code="E_TOOL_FAILED")
    ledger.mark_step("job-2", 0, "ok")
    remaining = ledger.remaining_steps("job-2")
    # index 0 is done; index 1 is CONFIRM (fresh approval needed, never auto-runs)
    assert [i for i, _ in remaining] == [2]
    assert ledger.remaining_steps("missing") == []


def test_ledger_lists_jobs_newest_first(ledger):
    ledger.upsert("old", state="completed", plan=PLAN, started_at=1.0)
    ledger.upsert("new", state="failed", plan=PLAN, started_at=2.0, error_code="E_TOOL_FAILED")
    jobs = ledger.list_jobs()["jobs"]
    assert [j["job_id"] for j in jobs] == ["new", "old"]


# ---------------------------------------------------------- browser history

def _hist_file(path: pathlib.Path, rows):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE urls(id INTEGER PRIMARY KEY, url TEXT, title TEXT, "
                "last_visit_time INTEGER, visit_count INTEGER)")
    for i, (url, title, ts, visits) in enumerate(rows):
        con.execute("INSERT INTO urls VALUES(?,?,?,?,?)", (i, url, title, ts, visits))
    con.commit(); con.close()


def test_browser_history_reads_real_rows_and_filters(tmp_path):
    hp = tmp_path / "History"
    _hist_file(hp, [("https://aura.example/docs", "AURA Docs", 133_000_000_000_000, 4),
                    ("https://other.example/", "Other", 133_100_000_000_000, 1)])
    hist = BrowserHistory(sources=[("chrome", hp)])
    out = hist.read(query="aura", limit=10)
    assert out["count"] == 1 and out["entries"][0]["title"] == "AURA Docs"
    assert out["sources"] == ["chrome"]
    all_rows = hist.read(query="", limit=5)
    assert all_rows["count"] == 2 and all_rows["entries"][0]["title"] == "Other"  # newest first


def test_browser_history_without_any_profile_is_honest(tmp_path):
    out = BrowserHistory(sources=[("chrome", tmp_path / "nope")]).read()
    assert out["count"] == 0 and out["entries"] == [] and "পাওয়া যায়নি" in out["note"]


# ------------------------------------------------------------------- tabview

class FakeTabBackend:
    def __init__(self):
        self.tabs_list = [{"tab_id": "tab-1", "title": "Home", "url": "https://home.example/"}]
        self.navigated = []

    def open(self, url):
        t = {"tab_id": f"tab-{len(self.tabs_list) + 1}", "title": url, "url": url}
        self.tabs_list.append(t)
        return dict(t)

    def navigate(self, tab_id, url):
        self.navigated.append((tab_id, url))
        return {"tab_id": tab_id, "navigated": True, "title": "After", "url": url}

    def tabs(self):
        return list(self.tabs_list)

    def read_text(self, tab_id):
        return "text"

    def close(self, tab_id):
        self.tabs_list = [t for t in self.tabs_list if t["tab_id"] != tab_id]


def test_navigate_tab_moves_the_current_tab_and_reports_the_truth():
    back = FakeTabBackend()
    tv = TabView(backend=back)
    out = tv.navigate("current", "https://example.com/page")
    assert out["navigated"] is True and out["url"] == "https://example.com/page"
    assert back.navigated == [("tab-1", "https://example.com/page")]
    with pytest.raises(AuraError):                     # javascript: never reaches a browser
        tv.navigate("current", "javascript:alert(1)")


# ------------------------------------------------------------------ handlers

class FakeLedger:
    def __init__(self):
        self.marked = []

    def list_jobs(self, limit=10):
        return {"jobs": [{"job_id": "j1", "state": "failed"}], "count": 1}

    def get_job(self, job_id):
        return {"job_id": job_id, "found": job_id == "j1", "steps": [], "actions": []}

    def remaining_steps(self, job_id):
        return [(0, {"verb": "click_element", "args": {"name": "OK"}})] if job_id == "j1" else []

    def mark_step(self, job_id, index, status):
        self.marked.append((job_id, index, status))


def _ev(verb, data):
    return types.SimpleNamespace(to_dict=lambda: {
        "verb": verb, "ok": True, "data": data, "ms": 5, "verified": True})


class FakeExec:
    def __init__(self):
        self.ran = []

    def execute(self, verb, args):
        self.ran.append((verb, args))
        if verb == "click_element":
            raise AuraError("no such element", code=Code.E_TOOL_FAILED)
        if verb == "find_on_screen":
            return _ev("find_on_screen", {"query": args["query"], "window": "",
                                          "found": True,
                                          "candidates": [{"rect": [0, 0, 20, 20], "window_title": "Settings"}]})
        if verb == "click_at":
            return _ev("click_at", {"window": args["window"], "x": args["x"],
                                    "y": args["y"], "clicked": True})
        raise AuraError("unexpected", code=Code.E_TOOL_FAILED)


def test_list_and_get_job_handlers_read_the_ledger():
    ex = types.SimpleNamespace(jobs=FakeLedger())
    assert _list_jobs(ex, {"limit": 5})["count"] == 1
    assert _get_job(ex, {"job_id": "j1"})["found"] is True
    assert _get_job(ex, {"job_id": "zzz"})["found"] is False


def test_resume_job_runs_only_remaining_steps_and_uses_the_alternative():
    led = FakeLedger()
    ex = FakeExec()
    setattr(ex, "jobs", led)
    out = _resume_job(ex, {"job_id": "j1"})
    assert out["resumed"] == [{"index": 0, "verb": "click_element",
                               "status": "alternative_ok",
                               "alternative": "find_on_screen+click_at"}]
    assert out["completed"] is True and out["stopped_at"] is None
    assert led.marked == [("j1", 0, "alternative_ok")]
    assert ("click_at", {"window": "Settings", "x": 10, "y": 10}) in ex.ran   # real rect centre


def test_resume_job_stops_honestly_when_the_alternative_fails_too():
    led = FakeLedger()
    ex = types.SimpleNamespace(jobs=led)

    def execute(verb, args):
        raise AuraError("everything broken", code=Code.E_TOOL_FAILED)
    ex.execute = execute
    out = _resume_job(ex, {"job_id": "j1"})
    assert out["completed"] is False and out["stopped_at"]["verb"] == "click_element"
    assert out["resumed"][0]["status"] == "failed"
    assert led.marked == [("j1", 0, "failed")]


def test_resume_job_refuses_a_job_it_cannot_find():
    ex = types.SimpleNamespace(jobs=FakeLedger())
    with pytest.raises(AuraError):
        _resume_job(ex, {"job_id": "zzz"})


def test_navigate_and_history_handlers_wire_through(tmp_path):
    back = FakeTabBackend()
    ex = types.SimpleNamespace(tabview=TabView(backend=back), history=None)
    out = _navigate_tab(ex, {"url": "https://example.com/"})
    assert out["navigated"] is True and back.navigated
    hp = tmp_path / "History"
    _hist_file(hp, [("https://a.example/", "A", 1, 1)])
    setattr(ex, "history", BrowserHistory(sources=[("chrome", hp)]))
    assert _browser_history(ex, {"limit": 5})["count"] == 1


# ------------------------------------------------------- contracts + prompt

def test_job_intents_skip_the_model():
    from myagent.orchestration.local_intents import local_plan
    plan = local_plan("resume_job:job-1")
    assert plan is not None and plan.steps[0].verb == "resume_job"
    assert plan.steps[0].args == {"job_id": "job-1"}
    plan = local_plan("resume job task-2")
    assert plan is not None and plan.steps[0].args == {"job_id": "task-2"}
    plan = local_plan("কাজের হিসাব দেখাও")
    assert plan is not None and plan.steps[0].verb == "list_jobs"


def test_model_contract_is_56_verbs_with_honest_classes():
    model = json.loads((ROOT / "review_assets" / "AURA_v7_model.json").read_text(encoding="utf-8"))
    by = {t["verb"]: t for t in model["tools"]}
    assert len(by) == 56
    assert by["list_jobs"]["cls"] == "R0" and by["get_job"]["cls"] == "R0"
    assert by["browser_history"]["cls"] == "R0"
    assert by["resume_job"]["cls"] == "R2" and by["navigate_tab"]["cls"] == "R2"
    assert by["run_shell"]["cls"] == "R5"


def test_new_verbs_are_in_the_schema_with_approval_where_due():
    schema = json.loads((ROOT / "contracts" / "tools.schema.json").read_text(encoding="utf-8"))
    by = schema["x-verbs"]
    assert by["list_jobs"]["argsSchema"]["required"] == []
    assert by["get_job"]["argsSchema"]["required"] == ["job_id"]
    assert by["resume_job"]["requiresApproval"] is True
    assert by["navigate_tab"]["requiresApproval"] is True
    assert by["browser_history"]["requiresApproval"] is False


def test_the_prompt_now_carries_the_multi_step_promise():
    assert "alternative path is tried automatically" in GOLDEN_RULE_WORKFLOW
    assert "resume_job continues only the steps that never finished" in GOLDEN_RULE_WORKFLOW
