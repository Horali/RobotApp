"""The step/recovery engine: Guard 0 -> 0.5 -> 2a -> 2b -> 2c -> 2d, and never a second press (self-healing §2-§4)."""

import json
from pathlib import Path

import pytest

from robotapp import recovery
from robotapp.errors import NonRecoverableStop, StepFailed
from robotapp.fake import FakePhone, FakeScreen, fake_guard
from robotapp.journal import Journal
from robotapp.recovery import RecoveryContext, Step, StepRunner, detect_non_recoverable
from robotapp.ui import Element, Signature

TIKTOK = "com.zhiliaoapp.musically"
EDITOR = Signature("tiktok editor", any_of=("add sound", "edit cover"))
POPUP = [Element(text="Continue editing this post?"), Element(text="Save draft", clickable=True),
         Element(text="Discard", clickable=True)]
EDITOR_SCREEN = [Element(text="Add sound", clickable=True), Element(text="Post", clickable=True)]


def _ctx(tmp_path: Path, *, user: int = 10, journal=None, **kw) -> RecoveryContext:
    phone = kw.pop("phone", None) or FakePhone(guard=fake_guard())
    screen = kw.pop("screen", None) or FakeScreen(EDITOR_SCREEN)
    now = [0.0]

    def fake_sleep(seconds: float) -> None:      # a fake clock: waits cost no real time
        now[0] += max(seconds, 0.5)

    kw.setdefault("sleep", fake_sleep)
    kw.setdefault("clock", lambda: now[0])
    return RecoveryContext(phone=phone, screen=screen, platform="tiktok", package=TIKTOK, user=user,
                           incidents_dir=tmp_path / "incidents", job_id="job1", upload_id="up1", brand="Speed",
                           journal=journal, **kw)


def _bundles(tmp_path: Path) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "incidents").glob("*/*/incident.json")]


# -- Guard 0 ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("level,temp,scope,kind", [
    (29, 40.0, "phone", "battery"),
    (85, 46.5, "phone", "heat"),
])
def test_a_hot_or_flat_phone_stops_every_brand(level, temp, scope, kind):
    phone = FakePhone(guard=fake_guard())
    phone.battery_level, phone.battery_temp = level, int(temp * 10)
    found = detect_non_recoverable(phone, EDITOR_SCREEN)
    assert found is not None and found[:2] == (scope, kind)


@pytest.mark.parametrize("texts,kind", [
    (["Verify you are human"], "captcha"),
    (["Enter your password"], "password"),
    (["Enter the 6-digit verification code"], "2fa"),
    (["You are logged out"], "logged_out"),
])
def test_a_human_wall_stops_one_brand(texts, kind):
    found = detect_non_recoverable(FakePhone(guard=fake_guard()), [Element(text=t) for t in texts])
    assert found is not None and found[:2] == ("brand", kind)


def test_normal_posting_screens_are_not_a_human_wall():
    phone = FakePhone(guard=fake_guard())
    phone.battery_temp = 452
    for screen in (EDITOR_SCREEN, POPUP,
                   [Element(text="Create"), Element(text="Log in to save your draft")],
                   [Element(text="Upload Short"), Element(text="Save draft")]):
        assert detect_non_recoverable(phone, screen) is None


def test_guard0_saves_a_bundle_and_raises_with_the_scope(tmp_path):
    phone = FakePhone(guard=fake_guard())
    phone.battery_temp = 470
    step = Step("editor", lambda: None, expect_before=EDITOR)
    with pytest.raises(NonRecoverableStop) as caught:
        StepRunner(_ctx(tmp_path, phone=phone)).run(step)
    assert caught.value.scope == "phone" and caught.value.kind == "heat"
    assert caught.value.as_event()["scope"] == "phone"
    assert [b["result"] for b in _bundles(tmp_path)] == ["needs_human"]
    assert phone.commands.count("dumpsys battery") == 1        # 0 retries: asked once, stopped


# -- Guard 0.5 -------------------------------------------------------------------------------------
def test_guard_transport_switches_back_to_the_space_and_brings_the_app_forward(tmp_path):
    phone = FakePhone(guard=fake_guard())
    phone.current = 0
    phone._fore = "com.android.launcher3"
    engine = recovery.RecoveryEngine(_ctx(tmp_path, phone=phone))
    engine.guard_transport()
    assert phone.current == 10
    assert "input keyevent KEYCODE_WAKEUP" in phone.commands
    assert "svc power stayon true" not in phone.commands
    assert [a["action"] for a in engine.attempts] == ["switch to user 10", f"bring {TIKTOK} forward"]


def test_guard_transport_leaves_an_expected_overlay_alone(tmp_path):
    phone = FakePhone(guard=fake_guard())
    phone.current = 10
    phone._fore = "com.android.vending"
    engine = recovery.RecoveryEngine(_ctx(tmp_path, phone=phone))
    engine.guard_transport()
    assert engine.attempts == []


# -- Stage 2a --------------------------------------------------------------------------------------
def test_a_known_popup_is_closed_and_the_step_runs(tmp_path):
    screen = FakeScreen(POPUP)
    calls = []
    tap = screen.tap

    def tap_and_move(element):
        tap(element)
        if element.text == "Save draft":
            screen.show(EDITOR_SCREEN)

    screen.tap = tap_and_move

    def action():
        calls.append(1)
        screen.show([Element(text="Uploading")])

    step = Step("editor", action, expect_before=EDITOR, expect_after=Signature("uploading", any_of=("uploading",)))
    StepRunner(_ctx(tmp_path, screen=screen)).run(step)
    assert screen.taps[0] == "Save draft" and calls == [1]
    assert [b["result"] for b in _bundles(tmp_path)] == ["recovered"]


def test_a_rule_at_its_cap_is_not_tapped_again(tmp_path):
    screen = FakeScreen([Element(text="Additional files"), Element(text="Download from Play", clickable=True),
                         Element(text="Dismiss", clickable=True)])
    ctx = _ctx(tmp_path, screen=screen)
    ctx.popup_counts["play_additional_files"] = 4
    engine = recovery.RecoveryEngine(ctx)
    assert engine.stage_2a(Step("create", lambda: None), screen.current) is False
    assert "Dismiss" not in screen.taps
    assert engine.attempts[0]["rule"] == "play_additional_files"


def test_leave_play_takes_the_app_away_from_play(tmp_path):
    screen = FakeScreen([Element(text="Additional files"), Element(text="Download from Play", clickable=True)])
    phone = FakePhone(guard=fake_guard())
    step = Step("create", lambda: None, expect_before=EDITOR, budget=1)
    with pytest.raises(StepFailed):
        StepRunner(_ctx(tmp_path, screen=screen, phone=phone)).run(step)
    assert f"force-stop {TIKTOK}" not in phone.commands        # the rule names Play, not the app
    assert any("com.android.vending" in c for c in phone.commands)


# -- Stage 2b --------------------------------------------------------------------------------------
def test_an_unknown_dialog_gets_a_safe_dismissal_and_a_log_line(tmp_path):
    screen = FakeScreen([Element(text="New feature!"), Element(text="Not now", clickable=True),
                         Element(text="Try it", clickable=True)])
    engine = recovery.RecoveryEngine(_ctx(tmp_path, screen=screen))
    step = Step("editor", lambda: None, expect_before=EDITOR)
    assert engine.stage_2b(step, screen.current) is True
    assert "Not now" in screen.taps and "Try it" not in screen.taps
    line = json.loads((tmp_path / "incidents" / "new_popups.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert line["action"] == "tap:not now" and line["worked"] is False
    assert "New feature!" in line["texts"] and "Not now" in line["buttons"]


def test_an_unknown_dialog_with_only_deny_buttons_is_left_with_back(tmp_path):
    screen = FakeScreen([Element(text="Delete this draft?"), Element(text="Delete", clickable=True),
                         Element(text="OK", clickable=True)])
    engine = recovery.RecoveryEngine(_ctx(tmp_path, screen=screen))
    engine.stage_2b(Step("editor", lambda: None), screen.current)
    assert screen.taps == ["back"]


def test_an_unknown_dialog_about_deleting_still_takes_a_plain_cancel(tmp_path):
    screen = FakeScreen([Element(text="Delete this draft?"), Element(text="Delete", clickable=True),
                         Element(text="Cancel", clickable=True)])
    engine = recovery.RecoveryEngine(_ctx(tmp_path, screen=screen))
    engine.stage_2b(Step("editor", lambda: None), screen.current)
    assert screen.taps == ["Cancel"]


def test_allow_unknown_dismiss_false_skips_stage_2b(tmp_path):
    screen = FakeScreen([Element(text="New feature!"), Element(text="Not now", clickable=True)])
    engine = recovery.RecoveryEngine(_ctx(tmp_path, screen=screen))
    assert engine.stage_2b(Step("editor", lambda: None, allow_unknown_dismiss=False), screen.current) is False
    assert screen.taps == []


# -- Stage 2c --------------------------------------------------------------------------------------
def test_back_returns_to_the_expected_screen(tmp_path):
    screen = FakeScreen([Element(text="Recommended for you")])
    engine = recovery.RecoveryEngine(_ctx(tmp_path, screen=screen))
    step = Step("editor", lambda: None, expect_before=EDITOR)

    def back():
        screen.taps.append("back")
        screen.show(EDITOR_SCREEN)

    screen.press_back = back
    assert engine.stage_2c(step, screen.current) is True


def test_one_pre_post_restart_at_most(tmp_path):
    restarts = []
    ctx = _ctx(tmp_path, restart_app=lambda: restarts.append(1),
               screen=FakeScreen([Element(text="some other screen")]))
    engine = recovery.RecoveryEngine(ctx)
    step = Step("editor", lambda: None, expect_before=EDITOR)
    assert engine.stage_2c(step, []) is True
    assert restarts == [1]
    assert engine.stage_2c(step, []) is False
    assert restarts == [1]


def test_no_restart_once_post_is_claimed(tmp_path):
    journal = Journal(tmp_path / "robot.db")
    journal.start_job("job1", "sitting")
    journal.claim_press("job1", "up1", "tiktok")
    restarts = []
    screen = FakeScreen([Element(text="some other screen")])
    ctx = _ctx(tmp_path, journal=journal, restart_app=lambda: restarts.append(1), screen=screen)
    assert recovery.RecoveryEngine(ctx).stage_2c(Step("editor", lambda: None, expect_before=EDITOR,
                                                     phase="press_post"), []) is False
    assert restarts == [] and screen.taps == ["back", "back"]
    journal.close()


def test_stage_2c_does_not_pass_when_expect_after_is_unmatched(tmp_path):
    phone = FakePhone(guard=fake_guard())
    phone._fore = "com.transsion.XOSLauncher"
    screen = FakeScreen([Element(text="Launcher")])
    ctx = _ctx(tmp_path, phone=phone, screen=screen)
    step = Step("open app", lambda: None, expect_before=None, expect_after=EDITOR)
    assert recovery.RecoveryEngine(ctx).stage_2c(step, screen.current) is False


# -- Stage 2d --------------------------------------------------------------------------------------
def test_the_space_vpn_is_checked_but_never_on_user_0(tmp_path):
    calls = []
    recovery.RecoveryEngine(_ctx(tmp_path, user=10, ensure_vpn=lambda: calls.append(10))).stage_2d()
    recovery.RecoveryEngine(_ctx(tmp_path, user=0, ensure_vpn=lambda: calls.append(0))).stage_2d()
    assert calls == [10]


# -- The runner ------------------------------------------------------------------------------------
def test_a_recoverable_error_is_retried_until_the_screen_is_back(tmp_path):
    screen = FakeScreen(EDITOR_SCREEN)
    tries = []

    def action():
        tries.append(1)
        if len(tries) == 1:
            screen.show(POPUP)
            raise TimeoutError("element gone")
        screen.show([Element(text="Done", clickable=True)])

    step = Step("editor", action, expect_before=EDITOR, expect_after=Signature("done", any_of=("done",)))
    StepRunner(_ctx(tmp_path, screen=screen)).run(step)
    assert len(tries) == 2 and "Save draft" in screen.taps


def test_budget_exhaustion_fails_before_post_with_a_bundle(tmp_path):
    screen = FakeScreen([Element(text="something else entirely")])
    step = Step("editor", lambda: None, expect_before=EDITOR, budget=2)
    with pytest.raises(StepFailed) as caught:
        StepRunner(_ctx(tmp_path, screen=screen)).run(step)
    assert caught.value.phase == "pre_post"
    assert [b["result"] for b in _bundles(tmp_path)] == ["failed_before_post"]


def test_post_once_the_press_is_never_repeated(tmp_path):
    journal = Journal(tmp_path / "robot.db")
    journal.start_job("job1", "sitting")
    presses = []

    def press():
        presses.append(1)
        claimed, why = journal.claim_press("job1", "up1", "tiktok")
        assert claimed, why
        raise TimeoutError("the tap landed, the answer did not")

    step = Step("press post", press, phase="press_post", expect_before=EDITOR, expect_after=Signature("uploading"))
    with pytest.raises(StepFailed) as caught:
        StepRunner(_ctx(tmp_path, screen=FakeScreen(EDITOR_SCREEN), journal=journal)).run(step)
    assert presses == [1]                                   # one press, ever
    assert caught.value.phase == "press_post"
    assert [b["result"] for b in _bundles(tmp_path)] == ["unsure_after_post"]
    journal.close()


def test_a_missing_post_screen_after_the_press_is_not_retried(tmp_path):
    journal = Journal(tmp_path / "robot.db")
    journal.start_job("job1", "sitting")
    journal.claim_press("job1", "up1", "tiktok")
    presses = []
    step = Step("press post", lambda: presses.append(1), phase="press_post", expect_before=EDITOR,
                expect_after=Signature("uploading", any_of=("uploading",)), budget=0)
    with pytest.raises(StepFailed):
        StepRunner(_ctx(tmp_path, screen=FakeScreen(EDITOR_SCREEN), journal=journal)).run(step)
    assert presses == [] and [b["result"] for b in _bundles(tmp_path)] == ["unsure_after_post"]
    journal.close()


def test_a_clean_step_leaves_no_bundle(tmp_path):
    screen = FakeScreen(EDITOR_SCREEN)

    def action():
        screen.show([Element(text="Done")])
        return "ok"

    step = Step("editor", action, expect_before=EDITOR, expect_after=Signature("done", any_of=("done",)))
    assert StepRunner(_ctx(tmp_path, screen=screen)).run(step) == "ok"
    assert _bundles(tmp_path) == []


def test_guard_transport_assigns_fresh_reconnected_screen(tmp_path):
    old_screen = FakeScreen([Element(text="stale")])
    fresh_screen = FakeScreen([Element(text="Add sound", clickable=True)])
    ctx = _ctx(tmp_path, screen=old_screen, reconnect_screen=lambda: fresh_screen)
    engine = recovery.RecoveryEngine(ctx)
    els = engine.guard_transport()
    assert ctx.screen is fresh_screen
    assert [e.text for e in els] == ["Add sound"]


def test_guard0_heat_cools_once_in_pre_post_then_resumes(tmp_path):
    phone = FakePhone(guard=fake_guard())
    phone.battery_temp = 470
    cooled = []

    def cool():
        cooled.append(1)
        phone.battery_temp = 390

    step = Step("editor", lambda: "ok", expect_before=EDITOR)
    ctx = _ctx(tmp_path, phone=phone, cool_down=cool)
    assert StepRunner(ctx).run(step) == "ok"
    assert cooled == [1]
    assert ctx.heat_cools == 1


def test_back_to_feed_leaves_profile_or_channel_on_all_three_platforms(tmp_path, monkeypatch):
    from robotapp.post.instagram import InstagramPoster
    from robotapp.post.tiktok import TikTokPoster
    from robotapp.post.youtube import YouTubePoster

    for mod in ("robotapp.post.youtube", "robotapp.post.instagram", "robotapp.post.tiktok"):
        monkeypatch.setattr(f"{mod}.time.sleep", lambda _s: None)

    j = Journal(tmp_path / "robot.db")

    # YouTube: You/Channel page still shows Home/Shorts bottom bar -> must tap Shorts tab.
    yt_screen = FakeScreen([
        Element(text="Your videos", bounds=(100, 500, 400, 560)),
        Element(text="View channel", bounds=(100, 300, 400, 360)),
        Element(desc="Home", bounds=(0, 2200, 216, 2340), clickable=True),
        Element(desc="Shorts", bounds=(216, 2200, 432, 2340), clickable=True),
        Element(desc="You", bounds=(864, 2200, 1080, 2340), clickable=True),
    ])
    orig_yt_tap = yt_screen.tap

    def yt_tap(e):
        orig_yt_tap(e)
        if (e.desc or e.text) == "Shorts":
            yt_screen.show([Element(desc="Home", bounds=(0, 2200, 216, 2340)), Element(desc="Shorts", bounds=(216, 2200, 432, 2340))])

    yt_screen.tap = yt_tap
    YouTubePoster(FakePhone(guard=fake_guard()), yt_screen, j, "j1")._back_to_feed()
    assert "Shorts" in yt_screen.taps

    # Instagram: Profile page still shows Home bottom bar -> must tap Home tab.
    ig_screen = FakeScreen([
        Element(text="Edit profile", bounds=(100, 500, 400, 560)),
        Element(text="Followers", bounds=(500, 300, 700, 360)),
        Element(desc="Home", bounds=(0, 2200, 216, 2340), clickable=True),
        Element(desc="Profile", bounds=(864, 2200, 1080, 2340), clickable=True),
    ])
    orig_ig_tap = ig_screen.tap

    def ig_tap(e):
        orig_ig_tap(e)
        if (e.desc or e.text) == "Home":
            ig_screen.show([Element(text="For you"), Element(text="Your story"), Element(desc="Home", bounds=(0, 2200, 216, 2340))])

    ig_screen.tap = ig_tap
    InstagramPoster(FakePhone(guard=fake_guard()), ig_screen, j, "j1")._back_to_feed()
    assert "Home" in ig_screen.taps

    # TikTok: Profile page still shows Home/Inbox bottom bar -> must tap Home tab.
    tt_screen = FakeScreen([
        Element(text="Edit profile", bounds=(100, 500, 400, 560)),
        Element(text="Followers", bounds=(500, 300, 700, 360)),
        Element(text="Home", bounds=(0, 2200, 216, 2340), clickable=True),
        Element(text="Inbox", bounds=(648, 2200, 864, 2340), clickable=True),
    ])
    orig_tt_tap = tt_screen.tap

    def tt_tap(e):
        orig_tt_tap(e)
        if (e.text or e.desc) == "Home":
            tt_screen.show([Element(text="For You"), Element(text="Home", bounds=(0, 2200, 216, 2340))])

    tt_screen.tap = tt_tap
    TikTokPoster(FakePhone(guard=fake_guard()), tt_screen, j, "j1")._back_to_feed()
    assert "Home" in tt_screen.taps
    j.close()

