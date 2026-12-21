"""v8.0 phase 2 — alternatives when a step fails: try one honest other path.

The master prompt: "একটা কাজ ব্যর্থ হলে AURA বিকল্প পথ চেষ্টা করবে।" This module is
the *pure* part of that promise: which fallback chains exist for a failed verb,
and how a chain step may reuse the previous step's real evidence (a rect the
screen search actually found — never a guessed coordinate).

Rules, all from the contract and the golden rule:

* one alternative pass per step, chains are tried in order, then honest failure;
* every alternative step is re-checked by the policy engine before it runs —
  an R2+ alternative that would need approval is NOT auto-run (the report says
  "বিকল্পটির অনুমতি লাগবে" instead);
* a chain never invents values: the click-after-search chain clicks only the
  rect `find_on_screen` actually returned, and aborts if there is no rect.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import quote_plus


@dataclass(frozen=True)
class AltStep:
    verb: str
    args: dict = field(default_factory=dict)
    use_found_rect: bool = False    # fill x/y from the previous find_on_screen result


Chain = list[AltStep]


def alternatives_for(verb: str, args: dict) -> list[Chain]:
    """Bounded fallback chains for a failed verb. [] = fail honestly, no detour."""
    a = dict(args or {})
    if verb == "click_element" and a.get("name"):
        return [[
            AltStep("find_on_screen", {"query": str(a["name"]),
                                       **({"window": a["window"]} if a.get("window") else {})}),
            AltStep("click_at", {"window": a.get("window", "")}, use_found_rect=True),
        ]]
    if verb == "play_youtube" and a.get("query"):
        return [[AltStep("open_url", {"url": "https://www.youtube.com/results?search_query="
                                             + quote_plus(str(a["query"]))})]]
    if verb == "search_web" and a.get("query"):
        return [[AltStep("open_url", {"url": "https://www.bing.com/search?q="
                                             + quote_plus(str(a["query"]))})]]
    if verb == "navigate_tab" and a.get("url"):
        return [[AltStep("open_url", {"url": str(a["url"])})]]      # system browser
    if verb == "open_app" and str(a.get("exe_id", "")).lower() in ("settings", "control"):
        return [[AltStep("open_windows_settings", {})]]
    if verb == "set_wifi_state":
        return [[AltStep("open_windows_settings", {"page": "network"})]]   # honest: opens the page
    if verb == "set_bluetooth_state":
        return [[AltStep("open_windows_settings", {"page": "bluetooth"})]]
    return []


def resolve_chain(chain: Chain, prior: dict | None) -> list[tuple[str, dict]]:
    """Turn a chain into concrete (verb, args) steps using real prior evidence.

    A `use_found_rect` step becomes click_at at the CENTER of the first rect the
    search returned. No rect → the chain stops there (returns []): a click we
    cannot ground is not an alternative, it is a guess.
    """
    out: list[tuple[str, dict]] = []
    for step in chain:
        if not step.use_found_rect:
            out.append((step.verb, dict(step.args)))
            continue
        hit = _first_hit(prior)
        if hit is None:
            return []
        rect, window_title = hit
        left, top, right, bottom = rect
        args = dict(step.args)
        args["x"] = int(left + (right - left) // 2)
        args["y"] = int(top + (bottom - top) // 2)
        if window_title:
            args["window"] = window_title          # evidence: which window the click lands in
        out.append((step.verb, args))
    return out


def _first_hit(result: dict | None) -> tuple[tuple[int, int, int, int], str] | None:
    """(rect, window_title) of the first real candidate — never a guessed one."""
    if not isinstance(result, dict):
        return None
    data = result.get("data") if isinstance(result.get("data"), dict) else result
    for cand in (data.get("candidates") or []):
        rect = cand.get("rect") if isinstance(cand, dict) else None
        if (isinstance(rect, (list, tuple)) and len(rect) == 4
                and all(isinstance(v, int) and not isinstance(v, bool) for v in rect)
                and rect[2] > rect[0] and rect[3] > rect[1]):
            return tuple(rect), str(cand.get("window_title") or "")  # type: ignore[return-value]
    return None
