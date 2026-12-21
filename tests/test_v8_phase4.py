"""v8.0 phase 4 (final) — File Explorer control + the voice guard + reliability
edges. Every check is deterministic (temp dirs, fake backends, temp SQLite).

The security invariants pinned here:
* open_file NEVER opens an executable/script — not even with consent (the
  suffix list is the boundary; running code is open_app's allow-list job);
* file paths outside the allow-roots are refused at BOTH the handler and the
  policy layer;
* a locked voice path reads (R0) but cannot mutate (R1) — and the lock itself
  is R2, so changing it needs the approval card;
* the burst cap bounds noisy loops;
* the job ledger survives a corrupt plan row (honest, never a crash).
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

from myagent.errors import AuraError, Code, ToolFailed                      # noqa: E402
from myagent.policy.policy import PolicyEngine, path_allowed               # noqa: E402
from myagent.security.voice_guard import BURST_MAX, VoiceGuard             # noqa: E402
from myagent.storage.db import Store                                       # noqa: E402
from myagent.tools.executor import (_open_file, _open_folder, _reveal_file, # noqa: E402
                                    _list_directory, _set_voice_lock)
from myagent.tools.fileops import DANGEROUS_SUFFIXES, FileOps, suffix_check  # noqa: E402


class FakeFileOpsBackend:
    def __init__(self):
        self.calls = []

    def open_folder(self, path):
        self.calls.append(("open_folder", path))
        return {"shell_accepted": True, "method": "explorer"}

    def select(self, path):
        self.calls.append(("select", path))
        return {"shell_accepted": True, "method": "explorer-select"}

    def open_document(self, path):
        self.calls.append(("open_document", path))
        return {"shell_accepted": True, "method": "startfile"}


# ------------------------------------------------------------ file explorer

def test_list_directory_is_bounded_and_honest(tmp_path):
    (tmp_path / "b-folder").mkdir()
    (tmp_path / "a-file.txt").write_text("hello")
    out = FileOps(backend=FakeFileOpsBackend()).list_directory(tmp_path)
    assert out["count"] == 2 and out["truncated"] is False
    assert [e["name"] for e in out["entries"]] == ["b-folder", "a-file.txt"]   # dirs first
    assert out["entries"][0]["is_dir"] is True and out["entries"][1]["bytes"] == 5
    with pytest.raises(ToolFailed):
        FileOps().list_directory(tmp_path / "missing")


def test_open_file_refuses_every_executable_suffix_even_with_approval():
    for suffix in sorted(DANGEROUS_SUFFIXES):
        with pytest.raises(AuraError) as exc:
            suffix_check(pathlib.Path(f"evil{suffix.upper()}"))     # case-insensitive
        assert exc.value.code == Code.E_POLICY_DENY
    # a plain document passes the check (no exception)
    suffix_check(pathlib.Path("report.docx"))


def test_file_handlers_verify_roots_before_touching_anything(tmp_path, monkeypatch):
    monkeypatch.setenv("AURA_HOME", str(tmp_path))
    back = FakeFileOpsBackend()
    ex = types.SimpleNamespace(
        fileops=FileOps(backend=back),
        _p=lambda raw: pathlib.Path(raw).expanduser().resolve(strict=False),
        _verify_roots=lambda p: (_ for _ in ()).throw(
            AuraError(f"outside allow-list: {p}", code=Code.E_SCOPE_DENIED))
            if not str(p).startswith(str(tmp_path)) else None)
    ok = tmp_path / "project"
    ok.mkdir()
    (ok / "notes.txt").write_text("x")
    assert _open_folder(ex, {"path": str(ok)})["opened"] is True
    assert _reveal_file(ex, {"path": str(ok / "notes.txt")})["revealed"] is True
    assert _open_file(ex, {"path": str(ok / "notes.txt")})["document"] is True
    assert _list_directory(ex, {"path": str(ok)})["count"] == 1
    with pytest.raises(AuraError):
        _open_folder(ex, {"path": "/etc"})                      # outside roots → refused
    assert back.calls == [("open_folder", str(ok)), ("select", str(ok / "notes.txt")),
                          ("open_document", str(ok / "notes.txt"))]   # nothing else ran


def test_policy_layer_also_blocks_outside_paths():
    engine = PolicyEngine()
    for verb in ("list_directory", "open_folder", "reveal_file", "open_file"):
        d = engine.decide(verb, {"path": "/definitely/outside/roots.txt"})
        assert d.verdict.value in ("DENY", "deny") or d.verdict.name == "DENY"
    assert not path_allowed("/etc/passwd", engine.allow_roots)


# ------------------------------------------------------------- voice guard

def _settings_conn(tmp_path):
    return Store(tmp_path / "aura.db").conn


def test_voice_lock_persists_and_blocks_only_mutation(tmp_path):
    conn = _settings_conn(tmp_path)
    guard = VoiceGuard(conn=conn)
    assert guard.is_locked() is False
    guard.check("get_volume", "R0")                       # reads fine unlocked
    guard.check("set_volume", "R1")                       # mutation fine unlocked
    assert guard.set_lock(True)["enabled"] is True
    # a FRESH guard over the same store — the "restart" case
    assert VoiceGuard(conn=_settings_conn(tmp_path)).is_locked() is True
    guard2 = VoiceGuard(conn=conn)
    guard2.check("get_volume", "R0")                      # reading is still fine
    with pytest.raises(ToolFailed) as exc:
        guard2.check("set_volume", "R1")                  # mutation refused, loudly
    assert "ভয়েস-লক" in str(exc.value)
    guard2.set_lock(False)
    assert VoiceGuard(conn=conn).is_locked() is False


def test_burst_cap_bounds_a_runaway_voice_loop(tmp_path):
    guard = VoiceGuard(conn=_settings_conn(tmp_path))
    for _ in range(BURST_MAX):
        guard.check("set_volume", "R1")
    with pytest.raises(ToolFailed) as exc:
        guard.check("set_volume", "R1")
    assert "ভয়েসগার্ড" in str(exc.value)
    guard.check("get_volume", "R0")                       # reads never burst


def test_set_voice_lock_handler_needs_the_real_store(tmp_path, monkeypatch):
    monkeypatch.setenv("AURA_HOME", str(tmp_path))
    ex = types.SimpleNamespace(guard=None)
    out = _set_voice_lock(ex, {"enabled": True})
    assert out == {"setting": "voice_lock", "enabled": True, "changed": True}
    assert VoiceGuard(conn=_settings_conn(tmp_path)).is_locked() is True


# ----------------------------------------------------------- reliability

def test_ledger_survives_a_corrupt_plan_row(tmp_path):
    from myagent.orchestration.jobs import JobLedger
    conn = _settings_conn(tmp_path)
    led = JobLedger(conn=conn)
    conn.execute("INSERT INTO tasks(id, session_id, state, plan_json, started_at) "
                 "VALUES('bad','x','failed','{not json',1.0)")
    conn.commit()
    jobs = led.list_jobs()
    assert jobs["count"] == 1                            # never a crash on read paths
    assert led.remaining_steps("bad") == []


def test_alternatives_are_bounded_and_never_loop():
    from myagent.orchestration.alternatives import alternatives_for, resolve_chain
    total = 0
    for verb in ("click_element", "play_youtube", "search_web", "navigate_tab",
                 "open_app", "set_wifi_state", "set_bluetooth_state", "open_file",
                 "reveal_file", "open_folder", "list_directory"):
        chains = alternatives_for(verb, {"name": "x", "query": "x", "url": "https://e.com/",
                                         "exe_id": "settings", "path": "x", "state": "on"})
        for c in chains:
            assert len(c) <= 3                          # one small detour, never a maze
            total += 1
    assert total <= 8


# ------------------------------------------------------------ contracts

def test_contract_is_61_verbs_and_voice_stays_24():
    model = json.loads((ROOT / "review_assets" / "AURA_v7_model.json").read_text(encoding="utf-8"))
    by = {t["verb"]: t for t in model["tools"]}
    assert len(by) == 61
    assert by["list_directory"]["cls"] == "R0" and by["open_folder"]["cls"] == "R1"
    assert by["reveal_file"]["cls"] == "R1" and by["open_file"]["cls"] == "R2"
    assert by["set_voice_lock"]["cls"] == "R2"           # security setting: permission first
    assert by["run_shell"]["cls"] == "R5"
    voice = json.loads((ROOT / "contracts" / "voice_tools.json").read_text(encoding="utf-8"))
    names = [t["name"] for t in voice]
    assert len(names) == 24
    assert not {"open_file", "set_voice_lock", "run_shell"} & set(names)   # audio stays read-only
