"""v8.0 phase 4 — File Explorer control: list, open, select (the screenshot gap).

The user showed AURA honestly saying it cannot select/open files in File
Explorer. These verbs close that gap — and the master prompt's rule rides with
them: nothing here ever runs a file.

* `list_directory` (R0) — a bounded, honest listing under the allow-roots.
* `open_folder` (R1) — navigate an Explorer window to a folder.
* `reveal_file` (R1) — open the folder AND select the file (`explorer /select,`).
* `open_file` (R2) — open a DOCUMENT with its default app. Executables and
  scripts (.exe/.bat/.ps1/…) are refused always, even with approval: running a
  file is `open_app`'s allow-list job, never this one.

Every launch is fixed argv (explorer.exe / os.startfile shape), no shell string
is ever built from user text. Paths pass the same `path_allowed` allow-roots
gate as read_file/write_file — enforced once more at policy level via FILE_VERBS.
"""
from __future__ import annotations

import os
import pathlib
import subprocess
from dataclasses import dataclass
from typing import Any, Protocol

from ..errors import AuraError, Code, ToolFailed

MAX_ENTRIES = 200

#: never openable through `open_file` — a click here would be a run
DANGEROUS_SUFFIXES = frozenset({
    ".exe", ".bat", ".cmd", ".com", ".scr", ".msi", ".msp", ".pif",
    ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh",
    ".hta", ".jar", ".reg", ".lnk", ".cpl", ".msc", ".sys", ".dll",
})

OPENABLE_LABEL = "ডকুমেন্ট ফাইল (এক্সিকিউটেবল নয়)"


def suffix_check(path: pathlib.Path) -> None:
    """The safety invariant: open_file opens documents, never code."""
    if path.suffix.casefold() in DANGEROUS_SUFFIXES:
        raise AuraError(
            f"নিরাপত্তা নিয়মে {path.suffix} ফাইল এভাবে খোলা যায় না — এটি চালানো হতে পারে। "
            "প্রোগ্রাম চালাতে open_app-এর allow-list ব্যবহার করো।",
            code=Code.E_POLICY_DENY)


class FileOpsBackend(Protocol):
    def open_folder(self, path: str) -> dict: ...
    def select(self, path: str) -> dict: ...
    def open_document(self, path: str) -> dict: ...


class WindowsFileOps:
    """Fixed-argv launches. `explorer.exe` for navigation, the shell's own
    document association for opening — no command line is composed from input."""

    def open_folder(self, path: str) -> dict:                        # pragma: no cover
        out = subprocess.run(["explorer.exe", path], shell=False, capture_output=True, timeout=15)
        return {"shell_accepted": out.returncode in (0, 1), "method": "explorer"}

    def select(self, path: str) -> dict:                             # pragma: no cover
        out = subprocess.run(["explorer.exe", f"/select,{path}"], shell=False,
                             capture_output=True, timeout=15)
        return {"shell_accepted": out.returncode in (0, 1), "method": "explorer-select"}

    def open_document(self, path: str) -> dict:                      # pragma: no cover
        os.startfile(path)                                           # default app, no argv
        return {"shell_accepted": True, "method": "startfile"}


@dataclass
class FileOps:
    backend: Any = None

    def _require(self) -> FileOpsBackend:
        if self.backend is None:
            self.backend = WindowsFileOps()
        return self.backend

    def list_directory(self, path: pathlib.Path) -> dict:
        if not path.exists() or not path.is_dir():
            raise ToolFailed(f"ফোল্ডার নেই: {path}")
        entries = []
        try:
            children = sorted(path.iterdir(), key=lambda p: (p.is_file(), p.name.casefold()))
        except OSError as exc:
            raise ToolFailed(f"ফোল্ডার পড়া যায়নি: {exc}") from exc
        truncated = len(children) > MAX_ENTRIES
        for child in children[:MAX_ENTRIES]:
            item: dict[str, Any] = {"name": child.name, "is_dir": child.is_dir()}
            if child.is_file():
                try:
                    item["bytes"] = child.stat().st_size
                except OSError:
                    pass
            entries.append(item)
        return {"path": str(path), "entries": entries, "count": len(entries),
                "truncated": truncated}

    def open_folder(self, path: pathlib.Path) -> dict:
        if not path.exists() or not path.is_dir():
            raise ToolFailed(f"ফোল্ডার নেই: {path}")
        out = self._require().open_folder(str(path))
        return {"path": str(path), "exists": True, "opened": True, **out}

    def reveal_file(self, path: pathlib.Path) -> dict:
        if not path.exists() or not path.is_file():
            raise ToolFailed(f"ফাইল নেই: {path}")
        out = self._require().select(str(path))
        return {"path": str(path), "exists": True, "revealed": True, **out}

    def open_file(self, path: pathlib.Path) -> dict:
        if not path.exists() or not path.is_file():
            raise ToolFailed(f"ফাইল নেই: {path}")
        suffix_check(path)                       # BEFORE any launch, always
        out = self._require().open_document(str(path))
        return {"path": str(path), "exists": True, "opened": True, "document": True, **out}
