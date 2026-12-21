"""v8.0 phase 2 — the job ledger (কাজের খতিয়ান): every task leaves an account.

The Maya-comparison lesson the user picked: "প্রতিটি কাজ একটি হিসাব রেখে যায়"।
AURA's account book is the tasks table it already had in its schema but never
filled — now every executed job is written down (goal plan, state, per-step
status, error) and stays there across app restarts and PC reboots, because it
is plain SQLite under AURA_HOME, not session memory.

`remaining_steps` is what makes a long job survivable: a job's saved plan plus
its per-step status says exactly which steps never finished — resume runs only
those, never the completed ones (recovery.py's rule: completed steps are never
re-run).

Read paths are pure over a sqlite connection, so tests use a temp database.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any


def _plan_of(raw: Any) -> dict:
    """A corrupt plan row is honest data, not a crash: read paths degrade to an
    empty plan (the reliability rule the phase-4 suite pins)."""
    if not raw:
        return {}
    try:
        plan = json.loads(raw)
        return plan if isinstance(plan, dict) else {}
    except (TypeError, ValueError):
        return {}


@dataclass
class JobLedger:
    conn: Any                     # sqlite3 connection (Store.conn in production)

    # ── write ─────────────────────────────────────────────────────────────
    def upsert(self, task_id: str, *, state: str, plan: dict | None = None,
               started_at: float | None = None, ended_at: float | None = None,
               error_code: str | None = None) -> None:
        now = time.time()
        self.conn.execute(
            "INSERT INTO tasks(id, session_id, state, plan_json, started_at, ended_at, error_code) "
            "VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET state=excluded.state, "
            "plan_json=COALESCE(excluded.plan_json, tasks.plan_json), "
            "ended_at=COALESCE(excluded.ended_at, tasks.ended_at), "
            "error_code=COALESCE(excluded.error_code, tasks.error_code)",
            (task_id, "ledger", state,
             json.dumps(plan, ensure_ascii=False) if plan is not None else None,
             started_at or now, ended_at, error_code))
        self.conn.commit()

    def mark_step(self, task_id: str, index: int, status: str) -> None:
        row = self.conn.execute("SELECT plan_json FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not row or not row[0]:
            return
        plan = _plan_of(row[0])
        steps = plan.get("steps") or []
        if 0 <= index < len(steps):
            steps[index]["status"] = status
            self.conn.execute("UPDATE tasks SET plan_json=? WHERE id=?",
                              (json.dumps(plan, ensure_ascii=False), task_id))
            self.conn.commit()

    # ── read ──────────────────────────────────────────────────────────────
    def list_jobs(self, limit: int = 10) -> dict:
        rows = self.conn.execute(
            "SELECT id, state, plan_json, started_at, ended_at, error_code "
            "FROM tasks ORDER BY started_at DESC LIMIT ?", (max(1, min(50, int(limit))),)).fetchall()
        jobs = []
        for r in rows:
            plan = _plan_of(r[2])
            steps = plan.get("steps") or []
            jobs.append({"job_id": r[0], "state": r[1],
                         "goal": " → ".join(s.get("verb", "?") for s in steps),
                         "steps": len(steps),
                         "done": sum(1 for s in steps if s.get("status") in ("ok", "alternative_ok")),
                         "started_at": r[3], "ended_at": r[4], "error_code": r[5]})
        return {"jobs": jobs, "count": len(jobs)}

    def get_job(self, job_id: str) -> dict:
        row = self.conn.execute(
            "SELECT id, state, plan_json, started_at, ended_at, error_code "
            "FROM tasks WHERE id=?", (job_id,)).fetchone()
        if row is None:
            return {"job_id": job_id, "found": False, "actions": [], "steps": []}
        plan = _plan_of(row[2])
        actions = [{"verb": a[0], "verdict": a[1], "created_at": a[2]} for a in self.conn.execute(
            "SELECT verb, verdict, created_at FROM actions WHERE task_id=? ORDER BY id",
            (job_id,)).fetchall()]
        return {"job_id": row[0], "found": True, "state": row[1],
                "started_at": row[3], "ended_at": row[4], "error_code": row[5],
                "steps": plan.get("steps") or [], "actions": actions}

    def remaining_steps(self, job_id: str) -> list[tuple[int, dict]]:
        """Steps that never finished AND were policy-ALLOW — the only ones resume may run.

        A CONFIRM step stays out: its approval card must be asked for again, not
        silently re-run from a saved plan.
        """
        row = self.conn.execute("SELECT plan_json FROM tasks WHERE id=?", (job_id,)).fetchone()
        if row is None or not row[0]:
            return []
        out: list[tuple[int, dict]] = []
        for i, s in enumerate(_plan_of(row[0]).get("steps") or []):
            if s.get("status") in ("ok", "alternative_ok"):
                continue
            if s.get("verdict") != "ALLOW":
                continue
            out.append((i, s))
        return out[:8]                                    # same step budget as the planner
