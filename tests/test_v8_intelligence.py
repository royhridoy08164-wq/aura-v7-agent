"""v8.0 — Screen Intelligence + Windows Navigation: brightness trio, find_on_screen,
verify_screen, the golden-rule workflow prompt, and every contract pin.

Every check is deterministic (fake backends, temp files) and runs on Linux CI —
the Windows-only subprocess paths are covered by their parse/verify helpers.
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "runtime"))

from myagent.errors import AuraError, Code, ToolFailed                     # noqa: E402
from myagent.orchestration.local_intents import local_plan                 # noqa: E402
from myagent.providers.router import GOLDEN_RULE_WORKFLOW, build_messages  # noqa: E402
from myagent.tools.brightness import BrightnessControl, parse_brightness   # noqa: E402
from myagent.tools.executor import TOOLS, _find_on_screen, _verify_screen  # noqa: E402
from myagent.tools.windows_uia import Snapshot, Uia                        # noqa: E402


#: a real 1x1 PNG — verify/find handlers must only read actual image bytes
PNG_1PX = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
           b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xcf"
           b"\xc0\xf0\x1f\x00\x05\x05\x02\x00\xbc\xd4\xf4\xa4\x00\x00\x00\x00IEND"
           b"\xaeB`\x82")


class FakeBrightnessBackend:
    def __init__(self, actual=60, drift=False):
        self.actual = actual
        self.drift = drift          # "the OS moved away from the requested value"
        self.set_calls = []

    def get(self):
        return self.actual

    def set(self, percent):
        self.set_calls.append(percent)
        if not self.drift:
            self.actual = percent
        return self.actual


# ---------------------------------------------------------------- brightness

def test_get_brightness_reads_real_value():
    ctrl = BrightnessControl(backend=FakeBrightnessBackend(actual=42))
    assert ctrl.get_brightness() == {"percent": 42}


def test_set_brightness_verifies_the_read_back_value():
    ctrl = BrightnessControl(backend=FakeBrightnessBackend(actual=10))
    result = ctrl.set_brightness(70)
    assert result == {"requested": 70, "percent": 70, "verified": True}


def test_set_brightness_admits_when_the_os_did_not_obey():
    ctrl = BrightnessControl(backend=FakeBrightnessBackend(actual=10, drift=True))
    result = ctrl.set_brightness(70)
    assert result["verified"] is False and result["percent"] == 10   # honest: never echoes 70


def test_adjust_brightness_clamps_and_reports_the_delta():
    ctrl = BrightnessControl(backend=FakeBrightnessBackend(actual=50))
    up = ctrl.adjust_brightness(20)
    assert up == {"before": 50, "requested": 70, "percent": 70, "verified": True, "delta": 20}
    down = ctrl.adjust_brightness(-90)                                # 70-90 → clamp 0
    assert down["requested"] == 0 and down["percent"] == 0 and down["delta"] == -70


def test_brightness_rejects_nonsense_before_touching_the_os():
    ctrl = BrightnessControl(backend=FakeBrightnessBackend())
    with pytest.raises(AuraError) as exc:
        ctrl.set_brightness(True)                                     # bool is not a percent
    assert exc.value.code == Code.E_SCHEMA_INVALID
    assert ctrl.set_brightness(150)["requested"] == 100               # clamped, never crashes
    assert ctrl._require().set_calls == [100]
    with pytest.raises(AuraError):
        ctrl.adjust_brightness(0)
    with pytest.raises(AuraError):
        ctrl.adjust_brightness(3.5)


def test_parse_brightness_is_fussy_about_what_it_believes():
    assert parse_brightness("70\n") == 70
    with pytest.raises(ToolFailed) as exc:
        parse_brightness("Access denied")                            # WMI absent / refused
    assert "উজ্জ্বলতা" in str(exc.value)                               # honest Bangla message
    with pytest.raises(ToolFailed):
        parse_brightness("420")                                      # out of range is not truth


def test_brightness_handlers_wire_through_the_executor():
    from myagent.tools.executor import _adjust_brightness, _get_brightness, _set_brightness
    ex = types.SimpleNamespace(brightness=BrightnessControl(backend=FakeBrightnessBackend(actual=5)))
    assert _get_brightness(ex, {})["percent"] == 5
    assert _set_brightness(ex, {"percent": 80})["percent"] == 80
    assert _adjust_brightness(ex, {"delta": -30})["percent"] == 50


# ------------------------------------------------------------- find_on_screen

class FakeUiaBackend:
    def __init__(self, hits):
        self.hits = hits

    def search_elements(self, window_title, query):
        return self.hits

    def describe(self, el):
        return el


def _snap(name):
    return Snapshot(window_title="Settings", name=name, control_type="Button",
                    automation_id="btn", rect=(10, 20, 110, 60))


def test_uia_search_returns_rect_bounded_candidates():
    uia = Uia(backend=FakeUiaBackend([_snap("Wi-Fi Toggle")]))
    out = uia.search("Settings", "wifi toggle")
    assert out[0].name == "Wi-Fi Toggle" and out[0].rect == (10, 20, 110, 60)


def test_uia_search_refuses_a_one_letter_query():
    uia = Uia(backend=FakeUiaBackend([]))
    with pytest.raises(AuraError):
        uia.search("", "a")


def test_find_on_screen_prefers_uia_rects():
    ex = types.SimpleNamespace(
        uia=Uia(backend=FakeUiaBackend([_snap("Wi-Fi Toggle")])), router=None, screen=None)
    result = _find_on_screen(ex, {"query": "wifi", "window": "Settings"})
    assert result["found"] is True
    assert result["candidates"][0]["source"] == "uia"
    assert result["candidates"][0]["rect"] == [10, 20, 110, 60]


def test_find_on_screen_falls_back_to_labelled_vision():
    from myagent.tools.screen import ScreenCapture  # noqa: F401  (import shape sanity)
    tmp = Path(pytest.importorskip("tempfile").mkdtemp()) / "shot.png"
    tmp.write_bytes(PNG_1PX)

    class FakeScreen:
        def take_screenshot(self):
            return {"path": str(tmp), "width": 2, "height": 2}

    class FakeRouter:
        def describe_image(self, data, prompt):
            assert b"PNG" in data[:8]
            return "x=120, y=80, w=40, h=20"

    ex = types.SimpleNamespace(
        uia=Uia(backend=FakeUiaBackend([])), router=FakeRouter(), screen=FakeScreen())
    result = _find_on_screen(ex, {"query": "wifi"})
    vision = [c for c in result["candidates"] if c.get("source") == "vision"]
    assert vision and vision[0]["ai_generated"] is True               # never pretends to be sure
    assert result["found"] is True


def test_find_on_screen_says_not_found_instead_of_guessing():
    class NoRouter:
        def describe_image(self, data, prompt):
            return "not found"

    tmp = Path(pytest.importorskip("tempfile").mkdtemp()) / "shot.png"
    tmp.write_bytes(PNG_1PX)

    class FakeScreen:
        def take_screenshot(self):
            return {"path": str(tmp), "width": 2, "height": 2}

    ex = types.SimpleNamespace(
        uia=Uia(backend=FakeUiaBackend([])), router=NoRouter(), screen=FakeScreen())
    result = _find_on_screen(ex, {"query": "missing button"})
    assert result["found"] is False and "পাওয়া যায়নি" in result["note"]
    with pytest.raises(AuraError):
        _find_on_screen(ex, {"query": "x"})


# -------------------------------------------------------------- verify_screen

def test_verify_screen_is_the_golden_rules_evidence(tmp_path):
    shot = tmp_path / "verify.png"
    shot.write_bytes(PNG_1PX)

    class FakeScreen:
        def take_screenshot(self):
            return {"path": str(shot), "width": 2, "height": 2}

    ex = types.SimpleNamespace(screen=FakeScreen())
    # window title counts as real screen text; OCR is absent in CI → honest note
    good = _verify_screen(ex, {"expectation": "settings", "window": "Settings"})
    assert good["verified"] is True and good["matched"] == ["settings"] and good["missing"] == []
    fail = _verify_screen(ex, {"expectation": "Flying Unicorns", "window": "Settings"})
    assert fail["verified"] is False
    assert fail["missing"] == ["flying", "unicorns"] and fail["matched"] == []
    assert fail["verified"] is (not fail["missing"] and bool(fail["expectation"]))  # no AI involved
    bare = _verify_screen(ex, {"window": "Settings"})
    assert bare["verified"] is False and "expectation দেওয়া হয়নি" in bare["note"]


# ------------------------------------------------------------ local intents

def test_local_brightness_intents_skip_the_model():
    plan = local_plan("brightness ৭০ করো")
    assert plan is not None and plan.steps[0].verb == "set_brightness"
    assert plan.steps[0].args == {"percent": 70}
    plan = local_plan("উজ্জ্বলতা বাড়াও")
    assert plan is not None and plan.steps[0].verb == "adjust_brightness"
    assert plan.steps[0].args == {"delta": 20}
    plan = local_plan("ব্রাইটনেস কমাও")
    assert plan is not None and plan.steps[0].args == {"delta": -20}
    plan = local_plan("brightness কত")
    assert plan is not None and plan.steps[0].verb == "get_brightness"


# ------------------------------------------------------- golden rule + pins

def test_the_golden_rule_rides_in_every_plan():
    messages = build_messages("change brightness", tools=[{"name": "set_brightness"}], lang="en")
    sys_text = messages[0].content
    assert GOLDEN_RULE_WORKFLOW in sys_text
    assert "never assume a click worked" in sys_text
    assert "VERIFY after every screen action" in sys_text


def test_v8_registry_has_the_five_new_verbs():
    for verb in ("get_brightness", "set_brightness", "adjust_brightness",
                 "find_on_screen", "verify_screen"):
        assert verb in TOOLS


def test_model_contract_is_61_verbs_with_honest_classes():
    model = json.loads((ROOT / "review_assets" / "AURA_v7_model.json").read_text(encoding="utf-8"))
    by = {t["verb"]: t for t in model["tools"]}
    assert len(by) == 61
    assert by["get_brightness"]["cls"] == "R0"
    assert by["set_brightness"]["cls"] == "R1"
    assert by["adjust_brightness"]["cls"] == "R1"
    assert by["find_on_screen"]["cls"] == "R2"                        # observe-then-touch gate
    assert by["verify_screen"]["cls"] == "R1"
    assert by["run_shell"]["cls"] == "R5"                             # deny invariant untouched


def test_voice_lock_is_exactly_24_r0_r1_tools_including_brightness_and_jobs():
    voice = json.loads((ROOT / "contracts" / "voice_tools.json")
                       .read_text(encoding="utf-8"))
    names = [t["name"] for t in voice]
    assert len(names) == 24 and len(set(names)) == 24
    assert names[-3:] == ["list_jobs", "get_job", "browser_history"]
    assert ["get_brightness", "set_brightness", "adjust_brightness"] == names[18:21]
    model = json.loads((ROOT / "review_assets" / "AURA_v7_model.json").read_text(encoding="utf-8"))
    by = {t["verb"]: t for t in model["tools"]}
    for name in names:
        assert by[name]["cls"] in ("R0", "R1")                        # no approval verb in audio


def test_brightness_tools_have_contract_args():
    schema = json.loads((ROOT / "contracts" / "tools.schema.json")
                        .read_text(encoding="utf-8"))
    by = schema["x-verbs"]
    assert by["set_brightness"]["argsSchema"]["required"] == ["percent"]
    assert by["adjust_brightness"]["argsSchema"]["required"] == ["delta"]
    assert set(by["find_on_screen"]["argsSchema"]["required"]) == {"query"}
    assert set(by["verify_screen"]["argsSchema"].get("properties", {})) == {"expectation", "window"}
    assert by["verify_screen"]["requiresApproval"] is False and by["find_on_screen"]["requiresApproval"] is True
