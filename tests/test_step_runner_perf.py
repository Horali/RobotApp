"""Regression tests for StepRunner snapshot handoff, Guard 0.5 u2 recovery, and adaptive polling."""

from __future__ import annotations

from pathlib import Path

from robotapp.fake import FakePhone, fake_guard
from robotapp.post.base import poll_adaptive, poll_elements, poll_screen_change
from robotapp.recovery import RecoveryContext, Step, StepRunner
from robotapp.ui import Element, Signature


def _el(text: str = "", desc: str = "") -> Element:
    return Element(text=text, desc=desc, resource_id="", bounds=(0, 0, 100, 100), clickable=True, enabled=True)


def test_step_runner_guard05_recovers_u2_drop_and_reuses_snapshot(tmp_path: Path) -> None:
    phone, reads, reconnects = FakePhone(guard=fake_guard()), [0], [0]

    class FlakyScreen:
        last_xml = ""

        def __init__(self, drop_first: bool) -> None:
            self._drop_first = drop_first

        def elements(self) -> list[Element]:
            reads[0] += 1
            if self._drop_first:
                self._drop_first = False
                raise RuntimeError("uiautomator2 server disconnected")
            return [_el("Home"), _el("Create"), _el("Profile")]

        def tap(self, element: Element) -> None: pass
        def press_back(self) -> None: pass
        def size(self) -> tuple[int, int]: return (1080, 2460)
        def screenshot(self, path: Path) -> None: path.write_bytes(b"")

    def reconnect() -> FlakyScreen:
        reconnects[0] += 1
        return FlakyScreen(drop_first=False)

    sig_home = Signature("home", any_of=("Home", "Create"))
    ctx = RecoveryContext(
        phone=phone, screen=FlakyScreen(drop_first=True), package="com.instagram.android",
        user=10, platform="instagram", job_id="job-u2", upload_id="u1",
        incidents_dir=tmp_path / "inc", reconnect_screen=reconnect, sleep=lambda _s: None,
    )
    runner = StepRunner(ctx)
    runner.run(Step(name="s1", action=lambda: "ok1", expect_before=sig_home, expect_after=sig_home, budget=1))
    assert reconnects[0] == 1
    reads_after_s1 = reads[0]

    seen_inside: list[list[Element] | None] = []

    def step2() -> str:
        seen = runner.take_before_seen()
        seen_inside.append(seen)
        runner.note_seen(seen)
        return "ok2"

    runner.run(Step(name="s2", action=step2, expect_before=sig_home, expect_after=sig_home), reuse_seen=True)
    assert seen_inside[0] is not None and reads[0] == reads_after_s1


def test_poll_helpers_backoff_and_detect_screen_changes() -> None:
    sleeps, now, calls = [], [0.0], [0]
    def fake_sleep(s: float) -> None:
        sleeps.append(s); now[0] += s
    def pred() -> str:
        calls[0] += 1; return "ready" if calls[0] >= 3 else ""

    assert poll_adaptive(pred, timeout_s=5.0, clock=lambda: now[0], sleep=fake_sleep) == "ready"
    assert sleeps == [0.08, 0.15]

    states, idx = [[_el("Editor"), _el("Next")], [_el("Caption"), _el("Share")]], [0]
    class StubScreen:
        def elements(self) -> list[Element]:
            out = states[min(idx[0], len(states) - 1)]; idx[0] += 1; return out

    screen = StubScreen()
    changed = poll_screen_change(screen, [_el("Editor"), _el("Next")], timeout_s=2.0, delays=(0.01,))
    assert changed is not None and any(e.text == "Share" for e in changed)
    last = poll_elements(screen, lambda els: any(e.text == "Never" for e in els), timeout_s=0.02, fallback_last=True, delays=(0.01,))
    assert any(e.text == "Share" for e in last)


def test_poll_screen_change_ignores_systemui_status_bar_ticks() -> None:
    def _sys(text: str) -> Element:
        return Element(text=text, desc="", resource_id="com.android.systemui:id/speed", bounds=(0, 0, 50, 40), clickable=False, enabled=True)

    before = [_el("New reel"), _el("0:29"), _sys("568")]
    states = [
        [_el("New reel"), _el("0:29"), _sys("363")],  # only status-bar speed changed: NOT a screen change
        [_el("Editor"), _el("Next"), _sys("120")],
    ]
    idx = [0]

    class TickScreen:
        def elements(self) -> list[Element]:
            out = states[min(idx[0], len(states) - 1)]
            idx[0] += 1
            return out

    res = poll_screen_change(TickScreen(), before, timeout_s=2.0, delays=(0.01,))
    assert idx[0] == 2
    assert res is not None and any(e.text == "Next" for e in res)
