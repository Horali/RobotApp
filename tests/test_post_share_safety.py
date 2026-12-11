"""Safety fixes for the post-Share paths of the perf stack (PRs #2-#9), from the 2026-12-12 review.

Risk 1: the press and every no-prior-publish guard read a FRESH screen, never a cached snapshot.
Risk 3: the link read never records an old clipboard link or the previous post's link.
Risks 2, 4, 5, 6: each speedup sits behind its own gate, default OFF (`robotapp/gates.py`).

The flow tests reuse the scripted screens of the per-app flow tests.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
import test_instagram_flow as ig_flow
import test_post_flow as tt_flow
import test_shell_batching_media as batch_tests
import test_upload_watch as uw_tests
import test_youtube_flow as yt_flow
import test_youtube_perf as yt_perf

from robotapp import gates, sitting, upload_watch
from robotapp.config import Settings
from robotapp.fake import FakePhone, FakeScreen, fake_guard
from robotapp.journal import Journal
from robotapp.post import base as base_mod
from robotapp.post.base import PostSpec, PosterFlowMixin
from robotapp.post.instagram import INSTAGRAM, InstagramPoster
from robotapp.post.tiktok import TIKTOK_US, TikTokPoster, _extract_tiktok_url
from robotapp.post.youtube import YOUTUBE, YouTubePoster
from robotapp.ui import Element

OLD_TT = "https://www.tiktok.com/@g2gchannel/video/7299999999999999999"
OLD_IG = "https://www.instagram.com/reel/OLDoldOLD01/"
OLD_YT = "https://youtube.com/shorts/OLDoldOLD01"


@pytest.fixture()
def journal(tmp_path):
    j = Journal(tmp_path / "robot.db")
    j.start_job("job-1", "post")
    yield j
    j.close()


@pytest.fixture(autouse=True)
def _fast_flows(monkeypatch):
    monkeypatch.setattr(TikTokPoster, "VIDEO_PAGE_WAIT_S", 0.05)
    monkeypatch.setattr(base_mod, "LINK_COPY_WAIT_S", 0.3)   # the stale-link poll must not slow the flow tests
    monkeypatch.setattr("robotapp.post.tiktok.engage", lambda phone, **kw: 1.0)
    monkeypatch.setattr("robotapp.post.instagram.engage", lambda phone, **kw: 1.0)
    monkeypatch.setattr("robotapp.post.youtube.engage", lambda phone, **kw: 1.0)
    # The made-up Reel code's time is years old (the old-link guard has its own tests).
    monkeypatch.setattr("robotapp.post.instagram.shortcode_time", lambda url: None)
    # A link that never lands makes Instagram read the profile again after 30 s (twice, plus a retry): not in tests.
    read_new_link = InstagramPoster._read_new_link
    monkeypatch.setattr(
        InstagramPoster, "_read_new_link",
        lambda self, pressed_at, tries=4, wait_s=0.0: read_new_link(self, pressed_at, tries=tries, wait_s=0.0),
    )


def _tt_spec() -> PostSpec:
    return PostSpec(upload_id="u1", platform="tiktok", video=Path("x.mp4"), length_s=41.0, caption="c")


def _flow(app: str, journal, screen_cls=None):
    """(poster, screen, spec) for one app, on the scripted screen of that app's flow test."""
    if app == "tiktok":
        screen = (screen_cls or tt_flow.ScriptedScreen)()
        return TikTokPoster(tt_flow.LinkedPhone(screen), screen, journal, "job-1"), screen, _tt_spec()
    if app == "instagram":
        screen = (screen_cls or ig_flow.ScriptedScreen)()
        return InstagramPoster(ig_flow.LinkedPhone(screen), screen, journal, "job-1"), screen, ig_flow.spec()
    screen = (screen_cls or yt_flow.ScriptedScreen)()
    return YouTubePoster(yt_flow.LinkedPhone(screen), screen, journal, "job-1"), screen, yt_flow.spec()


APPS = ("tiktok", "instagram", "youtube")
PRESS_STAGE = {"tiktok": "before press post", "instagram": "before press share", "youtube": "before press upload"}
PRESS_LABEL = {"tiktok": "Post", "instagram": "Share", "youtube": "Upload Short"}


# --- risk 1: fresh elements -----------------------------------------------------------------------------------


def _tick_reads(screen) -> None:
    """Every `elements()` read gets a unique `tick-N` element, so a test can tell a fresh read from an old one."""
    screen.reads = 0
    orig = screen.elements

    def elements():
        screen.reads += 1
        return [*orig(), Element(text=f"tick-{screen.reads}", bounds=(0, 0, 1, 1))]

    screen.elements = elements


def _spy_guards(poster, screen) -> list[tuple[str, int, int]]:
    """Record `(stage, tick of the elements the guard got, screen reads so far)` for every guard call."""
    calls: list[tuple[str, int, int]] = []
    orig = poster._guard_no_prior_publish

    def spy(stage, elements=None, **kwargs):
        ticks = [int(e.text[5:]) for e in (elements or []) if (e.text or "").startswith("tick-")]
        calls.append((stage, max(ticks, default=-1), screen.reads))
        return orig(stage, elements, **kwargs)

    poster._guard_no_prior_publish = spy
    return calls


@pytest.mark.parametrize("app", APPS)
def test_every_guard_and_the_press_read_a_fresh_screen(app, journal) -> None:
    poster, screen, spec = _flow(app, journal)
    _tick_reads(screen)
    calls = _spy_guards(poster, screen)
    result = poster.post(spec)
    assert result.outcome == "posted"
    assert screen.taps.count(PRESS_LABEL[app]) == 1
    stages = [c[0] for c in calls]
    assert PRESS_STAGE[app] in stages
    for stage, tick, reads in calls:
        # The guard got the newest read that existed at that moment: not a cached or runner snapshot.
        assert tick == reads, f"{app}: guard {stage!r} saw read {tick}, but {reads} reads had happened"


def test_the_fresh_read_check_catches_a_cached_snapshot(journal, monkeypatch) -> None:
    """The check above must have teeth: with the old `cached or safe` read it fails."""
    monkeypatch.setattr(PosterFlowMixin, "_fresh_elements",
                        lambda self: self._take_cached_elements() or self._safe_elements())
    poster, screen, spec = _flow("tiktok", journal)
    _tick_reads(screen)
    calls = _spy_guards(poster, screen)
    poster.post(spec)
    assert any(tick != reads for _stage, tick, reads in calls)


def test_fresh_elements_drops_the_cached_and_runner_snapshots(journal) -> None:
    screen = FakeScreen([Element(text="now", bounds=(0, 0, 1, 1))])
    poster = TikTokPoster(FakePhone(guard=fake_guard()), screen, journal, "job-1")
    poster._cached_elements = [Element(text="old", bounds=(0, 0, 1, 1))]
    runner = SimpleNamespace(taken=0, before_seen=[Element(text="older", bounds=(0, 0, 1, 1))])

    def take():
        runner.taken += 1
        seen, runner.before_seen = runner.before_seen, None
        return seen

    runner.take_before_seen = take
    poster._active_runner = runner
    els = poster._fresh_elements()
    assert [e.text for e in els] == ["now"]
    assert poster._cached_elements is None
    assert runner.before_seen is None and runner.taken == 1


# --- risk 3: stale clipboard ----------------------------------------------------------------------------------


@pytest.mark.parametrize("app,old", [("tiktok", OLD_TT), ("instagram", OLD_IG), ("youtube", OLD_YT)])
def test_a_copy_that_never_lands_records_no_link_and_presses_once(app, old, journal) -> None:
    """The clipboard keeps the previous post's link: the post ends UNSURE with no link, never the old link."""
    base = {"tiktok": tt_flow.ScriptedScreen, "instagram": ig_flow.ScriptedScreen,
            "youtube": yt_flow.ScriptedScreen}[app]

    class StaleScreen(base):
        def clipboard(self):
            return old

    poster, screen, spec = _flow(app, journal, StaleScreen)
    result = poster.post(spec)
    assert result.url is None
    assert result.outcome == "unsure_after_post"
    assert screen.taps.count(PRESS_LABEL[app]) == 1
    assert journal.pressed("job-1", "u1") is True


@pytest.mark.parametrize("app,old", [("tiktok", OLD_TT), ("youtube", OLD_YT)])
def test_a_new_link_that_lands_late_is_recorded_not_the_old_one(app, old, journal) -> None:
    """The first reads after "Copy link" still show the old link; then the new one lands and is taken."""
    base = {"tiktok": tt_flow.ScriptedScreen, "youtube": yt_flow.ScriptedScreen}[app]
    new = {"tiktok": "https://www.tiktok.com/@g2gchannel/video/7300000000000000001",
           "youtube": "https://youtube.com/shorts/j1a7ETNYOAI"}[app]

    class LateScreen(base):
        after_copy_reads = 0

        def clipboard(self):
            if "Copy link" not in self.taps:
                return old
            self.after_copy_reads += 1
            return old if self.after_copy_reads <= 2 else new

    poster, screen, spec = _flow(app, journal, LateScreen)
    result = poster.post(spec)
    assert result.outcome == "posted"
    assert result.url == new


def _clock(monkeypatch):
    now = [0.0]
    fake = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    monkeypatch.setattr(base_mod, "time", fake)
    return now


class _SeqScreen(FakeScreen):
    """A screen whose clipboard returns the given values in turn, then the last one for ever."""

    def __init__(self, values) -> None:
        super().__init__([])
        self.values = list(values)
        self.reads = 0

    def clipboard(self):
        self.reads += 1
        return self.values.pop(0) if len(self.values) > 1 else self.values[0]


def _tt_poster(journal, values, user: int = 0):
    return TikTokPoster(FakePhone(guard=fake_guard()), _SeqScreen(values), journal, "job-1", user=user)


def test_poll_waits_for_a_new_link_and_skips_the_old_one(journal, monkeypatch) -> None:
    now = _clock(monkeypatch)
    new = "https://www.tiktok.com/@g2gchannel/video/7300000000000000002"
    poster = _tt_poster(journal, [OLD_TT, OLD_TT, new])
    link, stale = poster._poll_fresh_clipboard(_extract_tiktok_url, OLD_TT, timeout_s=1.5)
    assert (link, stale) == (new, False)
    assert poster.screen.reads == 3 and now[0] < 1.5


def test_poll_gives_up_with_stale_seen_when_only_the_old_link_shows(journal, monkeypatch) -> None:
    now = _clock(monkeypatch)
    poster = _tt_poster(journal, [OLD_TT])
    link, stale = poster._poll_fresh_clipboard(_extract_tiktok_url, OLD_TT, timeout_s=1.5)
    assert (link, stale) == (None, True)
    assert now[0] >= 1.5   # it waited the whole time before giving up, like `main`'s flat 1.5 s


def test_poll_in_a_space_reads_once_because_u2_reads_the_owner_clipboard(journal, monkeypatch) -> None:
    now = _clock(monkeypatch)
    poster = _tt_poster(journal, [OLD_TT], user=11)
    link, stale = poster._poll_fresh_clipboard(_extract_tiktok_url, OLD_TT)
    assert (link, stale) == (None, True)
    assert poster.screen.reads == 1 and now[0] == 0.0


def test_a_link_recorded_for_an_earlier_post_of_the_sitting_is_not_recorded_again(tmp_path, monkeypatch) -> None:
    _clock(monkeypatch)
    prev = "https://www.tiktok.com/@g2gchannel/video/7300000000000000003"
    j1 = Journal(tmp_path / "a.db")
    first = _tt_poster(j1, [prev])
    assert first._accept_link(prev, None) == prev
    second = TikTokPoster(FakePhone(guard=fake_guard()), _SeqScreen([prev]), j1, "job-1")
    assert second._accept_link(prev, None) is None        # same sitting (same journal): rejected
    assert second._poll_fresh_clipboard(_extract_tiktok_url, None, timeout_s=0.3) == (None, True)
    other = Journal(tmp_path / "b.db")
    third = TikTokPoster(FakePhone(guard=fake_guard()), _SeqScreen([prev]), other, "job-1")
    assert third._accept_link(prev, None) == prev         # another sitting: no leak
    j1.close()
    other.close()


def test_link_baseline_reads_the_clipboard_before_the_tap(journal) -> None:
    poster = _tt_poster(journal, [OLD_TT])
    assert poster._link_baseline(_extract_tiktok_url) == OLD_TT
    assert _tt_poster(journal, [None])._link_baseline(_extract_tiktok_url) is None
    assert _tt_poster(journal, ["just some text"])._link_baseline(_extract_tiktok_url) is None


@pytest.mark.parametrize("a,b,same", [
    ("https://www.tiktok.com/@g2g/video/7300000000000000001", "https://tiktok.com/@other/video/7300000000000000001?is_from_webapp=1", True),
    ("https://www.tiktok.com/@g2g/video/7300000000000000001", "https://www.tiktok.com/@g2g/video/7300000000000000002", False),
    ("https://www.instagram.com/reel/AbCdEf12345/?igsh=xyz", "https://instagram.com/reels/AbCdEf12345", True),
    ("https://www.instagram.com/reel/AbCdEf12345/", "https://www.instagram.com/reel/abcdef12345/", False),   # case matters
    ("https://youtube.com/shorts/j1a7ETNYOAI", "https://youtu.be/j1a7ETNYOAI?si=abc", True),
    ("https://youtube.com/shorts/j1a7ETNYOAI", "https://www.youtube.com/watch?v=j1a7ETNYOAI&feature=share", True),
    ("https://youtube.com/shorts/j1a7ETNYOAI", "https://youtube.com/shorts/j1a7ETNYOAJ", False),
    ("https://vm.tiktok.com/ZSabc123/", "https://vm.tiktok.com/ZSabc123", True),
])
def test_link_key_names_the_post_not_the_url_decoration(a, b, same) -> None:
    assert (base_mod.link_key(a) == base_mod.link_key(b)) is same
    assert base_mod.link_key(None) is None and base_mod.link_key("  ") is None


@pytest.mark.parametrize("app,old,new", [
    ("tiktok", OLD_TT, "https://www.tiktok.com/@g2gchannel/video/7300000000000000009"),
    ("instagram", OLD_IG, "https://www.instagram.com/reel/NEWnewNEW02/"),
    ("youtube", OLD_YT, "https://youtube.com/shorts/NEWnewNEW02"),
])
def test_a_link_the_journal_holds_for_another_upload_is_never_recorded(app, old, new, journal) -> None:
    """Persistent memory (risk 3, spaces): a posted link of ANOTHER upload is rejected, even in a new sitting."""
    journal.mark("job-0", "posted", "u0", app, {"url": old})
    poster, _screen, spec = _flow(app, journal)
    poster._begin_link_scope(spec)                      # the post being read is "u1"
    decorated = old + ("&x=1" if "watch" in old else "?utm=1")
    assert poster._accept_link(decorated, None) is None   # same post, different decoration: still rejected
    assert poster._accept_link(new, None) == new          # a different post: fine
    # The post's OWN earlier link is not "another post": a re-read of "u0" may take its link again.
    again, _s, spec0 = _flow(app, journal)
    again._begin_link_scope(PostSpec(upload_id="u0", platform=app, video=spec0.video))
    assert again._accept_link(old, None) == old


def test_the_journal_lists_posted_urls_of_one_platform_only(journal) -> None:
    journal.mark("job-0", "posted", "u0", "tiktok", {"url": OLD_TT})
    journal.mark("job-0", "posted", "u1", "youtube", {"url": OLD_YT})
    journal.mark("job-0", "unsure_after_post", "u2", "tiktok", {"reason": "x"})
    journal.mark("job-0", "posted", "u3", "tiktok", {"url": None})
    assert journal.posted_urls("tiktok") == [OLD_TT]
    assert journal.posted_urls("tiktok", exclude_upload_id="u0") == []
    assert journal.posted_urls("youtube") == [OLD_YT]


def test_a_space_that_missed_the_copy_never_records_yesterdays_link(journal, monkeypatch) -> None:
    """The advisor's case: in a space u2 reads the owner clipboard (nothing), the "Copy link" tap misses, and the
    space's Chrome pastes yesterday's link. The journal knows that link belongs to upload "u0", so the post of "u1"
    ends UNSURE without a link, and Post was pressed once."""
    journal.mark("job-0", "posted", "u0", "tiktok", {"url": OLD_TT})

    class SpaceScreen(tt_flow.ScriptedScreen):
        def clipboard(self):
            return ""

    screen = SpaceScreen()
    poster = TikTokPoster(tt_flow.LinkedPhone(screen), screen, journal, "job-1", user=11)
    pasted: list[str] = []

    def fake_paste(phone, scr, user, pattern):
        pasted.append(pattern)
        return OLD_TT                         # Chrome pastes the owner's clipboard: yesterday's link

    monkeypatch.setattr("robotapp.clip.paste_in_chrome", fake_paste)
    monkeypatch.setattr(TikTokPoster, "_paste_into_search", lambda self: None)
    result = poster.post(_tt_spec())
    assert pasted, "the space's Chrome route was not tried"
    assert result.url is None
    assert result.outcome == "unsure_after_post"
    assert screen.taps.count("Post") == 1


# --- the gates: default OFF -----------------------------------------------------------------------------------

GATE_ENV = {
    "fast_upload_watch": "ROBOTAPP_FAST_UPLOAD_WATCH",
    "youtube_chrome_link_fallback": "ROBOTAPP_YOUTUBE_CHROME_LINK_FALLBACK",
    "batched_upload_probe": "ROBOTAPP_BATCHED_UPLOAD_PROBE",
    "skip_screen_check_between_posts": "ROBOTAPP_SKIP_SCREEN_CHECK_BETWEEN_POSTS",
}


def test_every_gate_defaults_off_and_follows_its_env_var(tmp_path, monkeypatch) -> None:
    assert set(GATE_ENV) == set(gates.GATE_NAMES)
    for env in GATE_ENV.values():
        monkeypatch.delenv(env, raising=False)
    empty = tmp_path / ".env"
    empty.write_text("", encoding="utf-8")
    assert not any(getattr(Settings(), name) for name in GATE_ENV)
    loaded = Settings.load(empty)
    assert not any(getattr(loaded, name) for name in GATE_ENV)
    assert not any(gates.enabled(name) for name in GATE_ENV)   # the test fixture's default Settings
    for name, env in GATE_ENV.items():
        monkeypatch.setenv(env, "1")
        assert getattr(Settings.load(empty), name) is True
        monkeypatch.setenv(env, "off")
        assert getattr(Settings.load(empty), name) is False
        monkeypatch.delenv(env)
    dotenv = tmp_path / "on.env"
    dotenv.write_text("ROBOTAPP_FAST_UPLOAD_WATCH=true\n", encoding="utf-8")
    assert Settings.load(dotenv).fast_upload_watch is True
    assert set(GATE_ENV) <= set(Settings().describe())


def test_gates_enabled_reads_settings_and_rejects_unknown_names(monkeypatch, gate_on) -> None:
    gate_on("batched_upload_probe")
    assert gates.enabled("batched_upload_probe") is True
    assert gates.enabled("fast_upload_watch") is False
    with pytest.raises(KeyError):
        gates.enabled("fast_upload_wacth")
    # An unreadable `.env` must never turn a gate ON.
    gates.reset()
    monkeypatch.setattr(Settings, "load", classmethod(lambda cls, env_file=None: (_ for _ in ()).throw(OSError("x"))))
    assert gates.enabled("fast_upload_watch") is False
    gates.reset()


def _active_upload_phone(package: str, active_until_s: float, now: list[float], user: int = 12):
    class _Phone(FakePhone):
        def __init__(self) -> None:
            super().__init__(guard=fake_guard())
            self.tx = 100_000

        def shell(self, command: str, timeout: int = 60) -> str:
            if "dumpsys notification" in command:
                if now[0] < active_until_s:
                    return (
                        f"NotificationRecord(0x1 pkg={package} user=UserHandle{{{user}}} id=9)\n"
                        "  android.title=String (Uploading)\n"
                        f"  android.text=String (Uploading {min(99, int(now[0] / 3.5))}%)\n"
                    )
                return ""
            if "/proc/net/dev" in command:
                if now[0] < active_until_s:
                    self.tx += 64 * 1024
                return f"  tun0: 1000 10 0 0 0 0 0 0 {self.tx} 10 0 0 0 0 0 0\n"
            return super().shell(command, timeout=timeout)

    return _Phone()


def _watch_reads(app: str, journal, monkeypatch, *, gate_on_fn=None) -> int:
    """How many UI reads the upload watch makes while the upload notification stays active for 100 s."""
    from robotapp.post import instagram as ig_mod
    from robotapp.post import tiktok as tt_mod
    from robotapp.post import youtube as yt_mod

    now, clock = uw_tests._fake_clock()
    if gate_on_fn:
        gate_on_fn("fast_upload_watch")
    reads = [0]

    def screen(els):
        class _Screen:
            def elements(self):
                reads[0] += 1
                return list(els)

            def press_back(self):
                pass

        return _Screen()

    if app == "tiktok":
        monkeypatch.setattr(tt_mod, "time", clock)
        poster = TikTokPoster(_active_upload_phone(TIKTOK_US, 100.0, now), screen(
            [uw_tests._el("For You"), uw_tests._el("Following"), uw_tests._el("Profile")]),
            journal, "job-1", package=TIKTOK_US, user=12)
        poster._wait_uploaded()
    elif app == "instagram":
        monkeypatch.setattr(ig_mod, "time", clock)
        poster = InstagramPoster(_active_upload_phone(INSTAGRAM, 100.0, now), screen(
            [uw_tests._el("For you"), uw_tests._el("Your story")]), journal, "job-1", user=12)
        poster._wait_shared()
    else:
        monkeypatch.setattr(yt_mod, "time", clock)
        poster = YouTubePoster(_active_upload_phone(YOUTUBE, 100.0, now), screen(
            [uw_tests._el("Home"), uw_tests._el("Shorts"), uw_tests._el("You")]), journal, "job-1", user=12)
        poster._wait_uploaded()
    assert now[0] >= 100.0   # the watch really waited for the upload notification to clear
    return reads[0]


@pytest.mark.parametrize("app", APPS)
def test_the_upload_watch_reads_the_ui_every_loop_unless_the_fast_gate_is_on(app, journal, monkeypatch, gate_on) -> None:
    off = _watch_reads(app, journal, monkeypatch)
    on = _watch_reads(app, journal, monkeypatch, gate_on_fn=gate_on)
    # OFF (default): the UI is read on every loop, so a pop-up after Share is seen at once.
    # ON: the UI is read about every 10 s while the notification is active.
    assert on <= 20, (app, on)
    assert off >= 2 * on, (app, off, on)


class _YtSpaceScreen(FakeScreen):
    """YouTube in a secondary space: You -> channel -> menu -> share sheet; u2 reads no clipboard there."""

    def __init__(self) -> None:
        super().__init__([
            yt_perf._el("Home", desc="Home", bounds=(0, 2200, 200, 2360), clickable=True),
            yt_perf._el("You", desc="You", bounds=(820, 2200, 1080, 2360), clickable=True),
        ])
        self.state = "home"

    def elements(self) -> list[Element]:
        if self.state == "you":
            return [yt_perf._el("View channel", bounds=(40, 300, 500, 360), clickable=True)]
        if self.state == "channel":
            return [yt_perf._el(desc="More actions", bounds=(900, 900, 1040, 1000), clickable=True)]
        if self.state == "menu":
            return [yt_perf._el("Share", bounds=(100, 1400, 900, 1500), clickable=True)]
        if self.state == "share":
            return [yt_perf._el("Copy link", bounds=(100, 1600, 900, 1700), clickable=True), yt_perf._el("Share to")]
        return super().elements()

    def tap(self, element: Element) -> None:
        label = (element.text or element.desc or "").strip()
        self.state = {"You": "you", "View channel": "channel", "More actions": "menu", "Share": "share"}.get(
            label, self.state)

    def clipboard(self):
        return None


def _yt_chrome_calls(journal, monkeypatch) -> int:
    from robotapp import clip as clip_mod

    chrome_calls = [0]

    def fake_paste(ph, sc, user, pattern):
        chrome_calls[0] += 1
        return "https://youtube.com/shorts/SpaceClip99"

    monkeypatch.setattr(clip_mod, "paste_in_chrome", fake_paste)
    poster = YouTubePoster(FakePhone(), _YtSpaceScreen(), journal, "job-1", package=YOUTUBE, user=11)
    poster._read_link()
    return chrome_calls[0]


def test_youtube_chrome_paste_fallback_is_off_by_default(journal, monkeypatch, gate_on) -> None:
    assert _yt_chrome_calls(journal, monkeypatch) == 0


def test_youtube_chrome_paste_fallback_runs_when_its_gate_is_on(journal, monkeypatch, gate_on) -> None:
    gate_on("youtube_chrome_link_fallback")
    assert _yt_chrome_calls(journal, monkeypatch) == 1


def test_the_batched_upload_probe_is_off_by_default_and_on_with_its_gate(gate_on) -> None:
    def joined_calls(phone):
        return sum("dumpsys notification" in c and "mAppUidStatsMap" in c for c in phone.calls)

    off_phone = batch_tests._BatchPhone()
    upload_watch.UploadProgressTracker().sample(off_phone, ["com.instagram.android"], user=10, now=1.0)
    assert joined_calls(off_phone) == 0
    assert any(c.startswith("dumpsys notification") for c in off_phone.calls)   # separate calls, as on `main`

    gate_on("batched_upload_probe")
    on_phone = batch_tests._BatchPhone()
    upload_watch.UploadProgressTracker().sample(on_phone, ["com.instagram.android"], user=10, now=1.0)
    assert joined_calls(on_phone) == 1


def test_guard_phone_checks_the_screen_by_default_and_skips_it_only_with_its_gate(tmp_path, monkeypatch, gate_on) -> None:
    seen: list[dict] = []

    def fake_detect(phone, elements, platform, **kwargs):
        seen.append(kwargs)
        return None

    monkeypatch.setattr(sitting, "detect_non_recoverable", fake_detect)
    spec = PostSpec(upload_id="u1", platform="tiktok", video=Path("x.mp4"), length_s=41.0, caption="c")
    sitting._guard_phone(FakePhone(guard=fake_guard()), spec, tmp_path, lambda event: None)
    assert seen[-1]["check_screen"] is True
    gate_on("skip_screen_check_between_posts")
    sitting._guard_phone(FakePhone(guard=fake_guard()), spec, tmp_path, lambda event: None)
    assert seen[-1]["check_screen"] is False
