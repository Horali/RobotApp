"""Tests for ClipMaker-ported mathematical humanization across swipes, taps, dwell, and typing."""

import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from robotapp import engage as engage_mod
from robotapp import ui
from robotapp.fake import FakePhone, fake_guard
from robotapp.human import DIGRAPHS, Humanizer
from robotapp.log import Secret
from robotapp.ui import Element, U2Screen


def test_curve_swipe_uses_sigmoid_accel_decel_and_safe_edges() -> None:
    h = Humanizer(seed=42)
    h.jitter_sigma = 0.0
    plan = h.curve_swipe(
        (540, 1800),
        (560, 500),
        width=1080,
        height=2400,
        sample_points=12,
        arc_scale=0.0,
        offset_px=0.0,
        clamp_edges=True,
    )
    assert len(plan.points) == 13
    dys = [abs(plan.points[i + 1][1] - plan.points[i][1]) for i in range(12)]
    assert dys[0] < dys[5] and dys[-1] < dys[6]

    clamped = h.curve_swipe((4, 2395), (1076, 3), width=1080, height=2400, clamp_edges=True)
    for x, y in clamped.points:
        assert 54 <= x <= 1026
        assert 24 <= y <= int(2400 * 0.94)


def test_feed_swipe_varies_start_end_and_press_holds_stay_under_long_press() -> None:
    h = Humanizer(seed=7)
    swipes = [h.feed_swipe(1080, 2400) for _ in range(10)]
    starts = {p.points[0] for p in swipes}
    ends = {p.points[-1] for p in swipes}
    assert len(starts) >= 5
    assert len(ends) >= 5
    assert all(p.segment_steps >= 2 for p in swipes)
    for _ in range(50):
        assert 35 <= h.tap_press_ms() <= 115


def test_fitts_law_and_tap_point_containment() -> None:
    h = Humanizer(seed=11)
    assert h.fitts_time(900.0, 20.0) > h.fitts_time(120.0, 220.0)
    small = (500, 500, 512, 512)
    for _ in range(50):
        tx, ty = h.tap_point(small)
        assert small[0] <= tx <= small[2]
        assert small[1] <= ty <= small[3]


def test_keystroke_planner_digraphs_safe_typos_and_final_buffer_invariant() -> None:
    h = Humanizer(seed=99)
    h.typo_probability = 0.35
    text = "Can Timmy keep #skiimasktimmy @timmyclips92 https://example.com/a_b\nWait 123 seconds!"
    steps = h.plan_keystrokes(text, allow_typos=True, allow_thinking=True)
    assert steps
    assert steps[-1].buffer == text

    # Protected tokens (#tag, @handle, URL, digits) never receive a typo step; plain prose words do.
    typos = [s for s in steps if s.is_typo]
    assert any(s.char == "\b" for s in typos)
    for s in typos:
        assert "#" not in s.buffer.split()[-1] if s.buffer.split() else True
        assert "@" not in s.buffer.split()[-1] if s.buffer.split() else True
        assert "http" not in s.buffer.split()[-1] if s.buffer.split() else True
        assert "123" not in s.buffer.split()[-1] if s.buffer.split() else True

    no_typo_steps = h.plan_keystrokes(text, allow_typos=False, allow_thinking=False)
    assert no_typo_steps[-1].buffer == text
    assert not any(s.is_typo for s in no_typo_steps)

    # Digraph speedup (~50 % delay on "th", "he", ...)
    assert "th" in DIGRAPHS
    d_h = Humanizer(seed=1)
    d_steps = d_h.plan_keystrokes("thqz", mean_s=0.200, std_s=0.0, allow_typos=False, allow_thinking=False)
    assert d_steps[1].delay_s < d_steps[2].delay_s  # 'h' after 't' ("th") halved vs 'q' after 'h'


def test_dwell_time_bounds_and_engage_curve_plus_adb_fallback(monkeypatch) -> None:
    h = Humanizer(seed=3)
    dwells = [h.dwell_time("medium", allow_quick_skip=True) for _ in range(40)]
    assert all(1.3 <= d <= 34.0 for d in dwells)
    assert any(d <= 3.2 for d in dwells)

    wib = timezone(timedelta(hours=7))
    now = [0.0]
    clock = SimpleNamespace(
        monotonic=lambda: now[0],
        sleep=lambda s: now.__setitem__(0, now[0] + max(0.0, float(s))),
    )
    fixed_dt = SimpleNamespace(now=lambda tz=None: datetime(2026, 12, 5, 7, 0, tzinfo=wib))
    monkeypatch.setattr(engage_mod, "time", clock)
    monkeypatch.setattr(engage_mod, "datetime", fixed_dt)

    phone = FakePhone(guard=fake_guard())
    curved = []

    class CurveScreen:
        def swipe_curve(self, plan) -> None:
            curved.append(plan)

    spent = engage_mod.engage(phone, minutes=(0.25, 0.25), screen=CurveScreen(), human=Humanizer(seed=5))
    assert spent >= 15.0
    assert len(curved) >= 1
    assert not any(cmd.startswith("input swipe") for cmd in phone.commands)

    # Dropped UiAutomator socket falls back cleanly to AdbPhone.swipe without failing.
    class BrokenScreen:
        def swipe_curve(self, plan) -> None:
            raise RuntimeError("u2 dropped")

    now[0] = 0.0
    spent2 = engage_mod.engage(phone, minutes=(0.25, 0.25), screen=BrokenScreen(), human=Humanizer(seed=5))
    assert spent2 >= 15.0
    assert any(cmd.startswith("input swipe") for cmd in phone.commands)


def test_u2screen_tap_streaming_typing_and_secret_redaction(monkeypatch, caplog) -> None:
    monkeypatch.setattr(ui, "time", SimpleNamespace(monotonic=lambda: 0.0, sleep=lambda s: None))

    clicks: list[tuple] = []
    set_texts: list[tuple] = []
    swipes: list[tuple] = []

    class FakeJsonRpc:
        def click(self, x, y, press_ms):
            clicks.append((x, y, press_ms))

        def setText(self, selector, text):
            set_texts.append((selector, text))

        def clearTextField(self, selector):
            set_texts.append((selector, ""))

        def swipePoints(self, ppoints, segment_steps):
            swipes.append((ppoints, segment_steps))

    class FakeUiObj:
        def __init__(self, selector) -> None:
            self.selector = selector
            self.exists = True

        def must_wait(self, timeout=3.0) -> None:
            return None

    class FakeDevice:
        def __init__(self) -> None:
            self.jsonrpc = FakeJsonRpc()

        def __call__(self, **kwargs):
            return FakeUiObj(kwargs)

        def window_size(self):
            return 1080, 2400

        def pos_rel2abs(self, x, y):
            return int(x), int(y)

        def click(self, x, y):
            clicks.append((x, y, 0))

    screen = U2Screen(FakeDevice(), guard=fake_guard())
    screen.human = Humanizer(seed=21)
    screen.human.typo_probability = 0.0

    # Refuses nav bar, sends 3-arg click with press hold for real element
    screen.tap(Element(desc="Overview", resource_id="com.android.systemui:id/overview", bounds=(0, 2300, 100, 2400)))
    assert clicks == []
    screen.tap(Element(text="Next", bounds=(900, 2200, 1050, 2320), clickable=True))
    assert len(clicks) == 1
    cx, cy, press_ms = clicks[0]
    assert 900 <= cx <= 1050 and 2200 <= cy <= 2320 and 35 <= press_ms <= 115

    # Curved swipe via jsonrpc.swipePoints
    screen.swipe_up()
    assert len(swipes) == 1
    assert len(swipes[0][0]) >= 10

    # Progressive streaming set_text
    set_texts.clear()
    screen.set_text("hello world #tag")
    assert len(set_texts) > 3
    assert set_texts[-1][1] == "hello world #tag"

    # Password streaming never logs raw secret
    set_texts.clear()
    secret = Secret("S3cretPass!")
    with caplog.at_level(logging.DEBUG):
        screen.type_secret(secret)
    assert set_texts[-1][1] == "S3cretPass!"
    assert "S3cretPass!" not in caplog.text
