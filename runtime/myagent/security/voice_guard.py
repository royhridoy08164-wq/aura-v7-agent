"""v8.0 phase 4 — the voice guard (ভয়েসগার্ড): who may change the PC by talking.

Honest scope. Real speaker recognition ("তোমার গলা চেনা") is a biometric ML
system — shipping a fake of that would be the exact lie the master prompt bans.
What IS real and is what this module does:

* **voice lock** — a user-controlled switch (`set_voice_lock`, R2, its approval
  card is exactly the master prompt's "security settings need permission").
  Locked: the audio path may READ (R0) but every state-changing R1 call is
  refused with a Bangla reason. Someone else at the desk hears nothing useful
  and can change nothing — the practical core of the voice-guardian idea.
* **burst cap** — at most N state-changing voice calls per window; a runaway
  model loop (or a noisy room) cannot spam volume/brightness/settings.
* every refusal is loud and honest (`ok:false`), never a silent no-op.

The lock lives in the settings table, so it survives restarts.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from ..errors import ToolFailed

SETTING_KEY = "voice_lock"
MUTATING_RISKS = frozenset({"R1"})          # R0 reads are always fine
BURST_MAX = 8
BURST_WINDOW_S = 60.0


@dataclass
class VoiceGuard:
    conn: Any = None                      # sqlite connection (settings table); fakes: dict-like
    _stamps: list[float] = field(default_factory=list)

    # ── the lock (persisted) ──────────────────────────────────────────────
    def is_locked(self) -> bool:
        if self.conn is None:
            return False
        try:
            row = self.conn.execute("SELECT value_json FROM settings WHERE key=?",
                                    (SETTING_KEY,)).fetchone()
        except Exception:                 # noqa: BLE001 — no settings table → unlocked
            return False
        if not row:
            return False
        raw = row[0] if isinstance(row, (tuple, list)) else row["value_json"]
        try:
            return bool(json.loads(raw))
        except (TypeError, ValueError):
            return False

    def set_lock(self, enabled: bool) -> dict:
        if self.conn is None:
            raise ToolFailed("settings store unavailable")
        self.conn.execute(
            "INSERT INTO settings(key, value_json, schema_version, updated_at) VALUES(?,?,1,?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
            (SETTING_KEY, json.dumps(bool(enabled)), time.time()))
        try:
            self.conn.commit()
        except Exception:                 # noqa: BLE001 — autocommit connections
            pass
        return {"setting": SETTING_KEY, "enabled": bool(enabled), "changed": True}

    # ── the burst cap (per process) ───────────────────────────────────────
    def observe_mutation(self, now: float | None = None) -> None:
        now = now or time.time()
        self._stamps = [t for t in self._stamps if now - t < BURST_WINDOW_S]
        if len(self._stamps) >= BURST_MAX:
            raise ToolFailed(
                f"ভয়েসগার্ড: {int(BURST_WINDOW_S)} সেকেন্ডে {BURST_MAX}টির বেশি পরিবর্তন করা যায় না — "
                "একটু থামো, তারপর আবার বলো।")
        self._stamps.append(now)

    # ── the one gate the voice path calls ─────────────────────────────────
    def check(self, verb: str, risk_class: str) -> None:
        if risk_class not in MUTATING_RISKS:
            return                            # R0 reads never touch the lock
        if self.is_locked():
            raise ToolFailed(
                f"ভয়েস-লক চালু আছে — কণ্ঠ থেকে '{verb}' করা যাবে না। অ্যাপ খুলে সেটিংস থেকে "
                "লক খুলো (নিরাপত্তা সেটিংস বদলাতে অনুমতি লাগে)।")
        self.observe_mutation()
