"""v8.0 phase 2 — `browser_history` (R0): what the browser has actually visited.

Read-only over the browser's own History SQLite file (Chrome / Edge / Aura's
managed profile). Never writes, never touches cookies or logins — titles and
URLs only, bounded. While the browser is running the file is locked, so the
reader copies it to a temp file first (the standard, safe way).

The house degrade rule: no browser profile, no sqlite, or an unreadable file →
honest ToolFailed / empty result with a Bangla hint. Nothing is invented.
"""
from __future__ import annotations

import os
import pathlib
import re
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass
from typing import Any

from ..errors import AuraError, Code, ToolFailed

MAX_ENTRIES = 50
_CHROME_EPOCH_OFFSET = 11_644_473_600          # microseconds since 1601 → unix


def _norm(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def default_history_paths() -> list[tuple[str, pathlib.Path]]:
    """(source label, path) for the browsers this machine may have — Windows layout."""
    candidates: list[tuple[str, pathlib.Path]] = []
    local = pathlib.Path(os.environ.get("LOCALAPPDATA", pathlib.Path.home()))
    home = pathlib.Path(os.environ.get("AURA_HOME", pathlib.Path.home() / ".aura"))
    candidates.append(("aura-managed", home / "browser-profile" / "Default" / "History"))
    candidates.append(("chrome", local / "Google" / "Chrome" / "User Data" / "Default" / "History"))
    candidates.append(("edge", local / "Microsoft" / "Edge" / "User Data" / "Default" / "History"))
    return candidates


@dataclass
class BrowserHistory:
    sources: list[tuple[str, pathlib.Path]] | None = None   # fakes pass their own

    def read(self, query: str = "", limit: int = 10) -> dict:
        limit = max(1, min(MAX_ENTRIES, int(limit)))
        q = _norm(query).casefold()
        entries: list[dict] = []
        seen: set[str] = set()
        used: list[str] = []
        errors: list[str] = []
        for label, path in (self.sources if self.sources is not None else default_history_paths()):
            if not path.exists():
                continue
            try:
                rows = self._read_file(path, q, limit)
            except Exception as exc:                     # noqa: BLE001 — honest per-source note
                errors.append(f"{label}: {str(exc)[:80]}")
                continue
            used.append(label)
            for r in rows:
                if r["url"] in seen:
                    continue
                seen.add(r["url"])
                entries.append(r)
        entries = entries[:limit]
        return {"entries": entries, "count": len(entries), "sources": used,
                "query": query,
                "note": ("কোনো ব্রাউজার হিস্ট্রি পাওয়া যায়নি" if not used
                         else ("কিছু সোর্স পড়া যায়নি: " + "; ".join(errors)) if errors else ""),
                **({"errors": errors} if errors else {})}

    def _read_file(self, path: pathlib.Path, query: str, limit: int) -> list[dict]:
        with tempfile.NamedTemporaryFile(suffix="-hist", delete=False) as tmp:
            tmp_path = pathlib.Path(tmp.name)
        try:
            shutil.copyfile(path, tmp_path)               # a running browser locks the original
            con = sqlite3.connect(f"file:{tmp_path}?mode=ro", uri=True, timeout=3)
            try:
                if query:
                    like = f"%{query}%"
                    rows = con.execute(
                        "SELECT url, title, last_visit_time, visit_count FROM urls "
                        "WHERE url LIKE ? OR title LIKE ? "
                        "ORDER BY last_visit_time DESC LIMIT ?", (like, like, limit)).fetchall()
                else:
                    rows = con.execute(
                        "SELECT url, title, last_visit_time, visit_count FROM urls "
                        "ORDER BY last_visit_time DESC LIMIT ?", (limit,)).fetchall()
            finally:
                con.close()
        finally:
            try:
                tmp_path.unlink()
            except OSError:
                pass
        out = []
        for url, title, last_visit, visits in rows:
            ts = None
            if isinstance(last_visit, int) and last_visit > 0:
                ts = int(last_visit / 1_000_000) - _CHROME_EPOCH_OFFSET
            out.append({"url": _norm(url), "title": _norm(title),
                        "last_visit": ts, "visits": visits})
        return out
