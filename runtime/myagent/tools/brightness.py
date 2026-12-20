"""Screen brightness (v8.0): get/set/adjust the display backlight on Windows.

Part of the P0 "Windows Navigation" family. The golden rule runs INSIDE the
verb: setting brightness always reads the value back afterwards and reports the
real number — a requested value is never echoed as if it had happened.

The OS call is a fixed-argv PowerShell WMI query (the netsh pattern): the only
thing interpolated is a validated integer 0..100, so no user text ever reaches
a command line. Desktop monitors without a controllable backlight fail honestly
("এই ডিভাইসে …") instead of pretending.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from typing import Any, Protocol

from ..errors import AuraError, Code, ToolFailed

_GET_SCRIPT = "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness"
_SET_SCRIPT = ("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods)"
               ".WmiSetBrightness(1, {pct}); "
               "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness")


def _run_powershell(script: str) -> str:
    try:
        out = subprocess.run(                      # noqa: S603 — fixed argv, no shell
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            shell=False, capture_output=True, timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolFailed(f"brightness query failed: {exc}") from exc
    if out.returncode != 0:
        err = (out.stderr or b"").decode("utf-8", errors="replace")[-200:]
        raise ToolFailed(f"brightness control refused (exit {out.returncode}): {err}")
    return (out.stdout or b"").decode("utf-8", errors="replace")


def parse_brightness(output: str) -> int:
    """The single number WMI prints — nothing else is trusted."""
    for line in (output or "").splitlines():
        line = line.strip()
        if re.fullmatch(r"\d{1,3}", line):
            value = int(line)
            if 0 <= value <= 100:
                return value
    raise ToolFailed("উজ্জ্বলতার মান পড়া যায়নি — এই ডিভাইসে সফটওয়্যার উজ্জ্বলতা নিয়ন্ত্রণ নেই "
                     "(ডেস্কটপ মনিটর/বাইরের পর্দায় সাধারণত এটি থাকে না)")


class BrightnessBackend(Protocol):
    def get(self) -> int: ...
    def set(self, percent: int) -> int: ...      # returns the value read BACK


class WindowsBrightnessBackend:
    def get(self) -> int:                        # pragma: no cover - Windows only
        return parse_brightness(_run_powershell(_GET_SCRIPT))

    def set(self, percent: int) -> int:          # pragma: no cover - Windows only
        return parse_brightness(_run_powershell(_SET_SCRIPT.format(pct=int(percent))))


@dataclass
class BrightnessControl:
    backend: Any = None

    def _require(self) -> BrightnessBackend:
        if self.backend is None:
            self.backend = WindowsBrightnessBackend()
        return self.backend

    @staticmethod
    def _percent(value: Any, name: str = "percent") -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise AuraError(f"brightness {name} must be an integer", code=Code.E_SCHEMA_INVALID)
        return max(0, min(100, int(value)))

    def get_brightness(self) -> dict:
        actual = self._require().get()
        return {"percent": actual}

    def set_brightness(self, percent: int) -> dict:
        want = self._percent(percent)
        actual = self._require().set(want)
        return {"requested": want, "percent": actual, "verified": actual == want}

    def adjust_brightness(self, delta: int) -> dict:
        if isinstance(delta, bool) or not isinstance(delta, int) or delta == 0:
            raise AuraError("brightness delta must be a non-zero integer", code=Code.E_SCHEMA_INVALID)
        b = self._require()
        before = b.get()
        want = max(0, min(100, before + int(delta)))
        actual = b.set(want)
        return {"before": before, "requested": want, "percent": actual,
                "verified": actual == want, "delta": actual - before}
