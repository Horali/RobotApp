"""[NFP] Replays of what the 2026-12-13 live bench found on the real phone (vtubers, space 11).

Each test is built from screens and links the phone really showed (15:30-16:30 WIB), not from invented ones.
They pin the five faults the bench found in the link-read path and the dark-screen fault:

1. Instagram saved a PROFILE link: "Options" -> "Share profile" -> "Copy link" on the profile page, and the
   caption's "more" was tapped as if it were the Reel menu.
2. A link that is a profile or home page was accepted by `url_matches_platform` (any instagram.com path).
3. TikTok read a STRANGER's video (@cortis_bighit): a failed tile tap + Back landed on the For You feed.
4. TikTok short links change on every "Copy link", so two reads of one post never compared equal.
5. With the screen off the poster waited 90 s for a home screen that could not appear.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import weblink
from robotapp.fake import FakePhone, FakeScreen, fake_guard
from robotapp.journal import Journal
from robotapp.nfp import bench
from robotapp.nfp.classes import CLASSES, classify
from robotapp.post import base, instagram as ig, tiktok as tt
from robotapp.ui import Element
from tests.test_sitting_rule6 import inside_the_window, rig  # noqa: F401 - fixtures used below


def el(text: str = "", desc: str = "", bounds=(0, 0, 100, 100), clickable: bool = True) -> Element:
    return Element(text=text, desc=desc, bounds=bounds, clickable=clickable)


# What the phone showed (Instagram, space 11, 2026-12-13 15:54).
IG_VIEWER = [
    el(desc="More actions for this post", bounds=(960, 1500, 1060, 1600)),
    el(desc="Like"), el(desc="Comment"), el(desc="Repost"),
    el(desc="Send post. Button. Double tap to choose a person to send this to.", bounds=(408, 2197, 480, 2335)),
    el(desc="Add to Saved"),
    el(text="more", bounds=(266, 2391, 365, 2441)),     # the caption's expander: the old code tapped THIS
]
IG_PROFILE = [
    el(text="Edit profile"), el(text="Share profile"), el(desc="Options", bounds=(936, 108, 1080, 276)),
    el(text="1posts", clickable=False), el(text="followers", clickable=False), el(desc="Reels"),
]


# -- 1. the Reel viewer's openers --------------------------------------------------------------------------

def test_the_reel_viewer_opens_with_the_paper_plane_never_the_caption_more():
    first = next(c for c in ig.InstagramPoster._reel_viewer_openers(IG_VIEWER) if c is not None)
    assert first.desc.startswith("Send post")
    assert all(c is None or c.text != "more" for c in ig.InstagramPoster._reel_viewer_openers(IG_VIEWER))


def test_the_profile_page_has_no_reel_opener_so_options_and_share_profile_are_never_tapped():
    assert ig.InstagramPoster._reel_viewer_openers(IG_PROFILE) == []
    assert ig.InstagramPoster._has_reel_opener(IG_PROFILE) is False


# -- 2. only a post's own link is a link ---------------------------------------------------------------------

@pytest.mark.parametrize("platform,url,ok", [
    ("instagram", "https://www.instagram.com/reel/Dg3O3R9yI6s/?hvrq=NThpZnJ1a2U4ZG5l", True),
    ("instagram", "https://www.instagram.com/horalixscripts8?cnvx=bW1rNDJlazR6OW0=", False),   # the profile link
    ("instagram", "https://www.instagram.com/", False),
    ("youtube", "https://youtube.com/shorts/BdjG28no41E?si=l3XGNueE1-kyF0YE", True),
    ("youtube", "https://youtu.be/BdjG28no41E", True),
    ("youtube", "https://www.youtube.com/@VTubersClips", False),
    ("tiktok", "https://www.tiktok.com/t/ZPF87ntNP/", True),
    ("tiktok", "https://www.tiktok.com/@vtubersclips70/video/7718546015002823966", True),
    ("tiktok", "https://www.tiktok.com/@vtubersclips70", False),
    ("tiktok", "https://www.tiktok.com/", False),
])
def test_only_the_link_of_one_post_is_accepted(platform, url, ok):
    assert base.is_post_link(platform, url) is ok
    assert base.url_matches_platform(platform, url) is ok


def test_a_profile_link_is_never_recorded_as_a_posts_link():
    p = ig.InstagramPoster(FakePhone(guard=fake_guard()), SimpleNamespace(), Journal(Path(":memory:")), "job", user=11)
    assert p._accept_link("https://www.instagram.com/horalixscripts8?cnvx=bW1", None) is None
    assert p._accept_link("https://www.instagram.com/reel/Dg3O3R9yI6s/", None) is not None


# -- 3 + 4. TikTok: the author of the link, and short links that change ---------------------------------------

def _resolver(table):
    return lambda url, timeout_s=12.0: table.get(url.strip())


def test_a_video_of_another_author_is_not_this_accounts_post(monkeypatch):
    monkeypatch.setattr(base, "resolve_short_link", _resolver({
        "https://www.tiktok.com/t/ZPFL3Yq3G/": "https://www.tiktok.com/@cortis_bighit/video/7708768628375751957?_r=1",
        "https://www.tiktok.com/t/ZPFLcWgbX/": "https://www.tiktok.com/@vtubersclips70/video/7718546015002823966?_r=1",
    }))
    assert base.link_author_ok("https://www.tiktok.com/t/ZPFL3Yq3G/", "@vtubersclips70") is False
    assert base.link_author_ok("https://www.tiktok.com/t/ZPFLcWgbX/", "vtubersclips70") is True
    assert base.link_author_ok("https://www.tiktok.com/t/UNKNOWN99/", "vtubersclips70") is None   # cannot prove
    assert base.link_author_ok("https://www.tiktok.com/t/ZPFLcWgbX/", "") is None                  # no handle known


def test_two_short_links_of_one_post_have_the_same_identity(monkeypatch):
    same = "https://www.tiktok.com/@vtubersclips70/video/7718546015002823966?_r=1"
    monkeypatch.setattr(base, "resolve_short_link", _resolver({
        "https://www.tiktok.com/t/ZPFLc9nQD/": same, "https://www.tiktok.com/t/ZPF87ntNP/": same}))
    assert base.link_key("https://www.tiktok.com/t/ZPFLc9nQD/") != base.link_key("https://www.tiktok.com/t/ZPF87ntNP/")
    assert base.link_identity("https://www.tiktok.com/t/ZPFLc9nQD/") == base.link_identity("https://www.tiktok.com/t/ZPF87ntNP/")


def test_the_public_profile_gives_the_post_made_after_the_press_and_waits_for_it(monkeypatch):
    now = {"t": 1_800_000_000.0}
    listings = [
        [{"id": "1", "url": "u1", "ts": now["t"] - 7200, "title": ""}],                      # only an old video
        [{"id": "2", "url": "u2", "ts": now["t"] + 20, "title": ""},
         {"id": "1", "url": "u1", "ts": now["t"] - 7200, "title": ""}],                      # the new one appeared
    ]
    monkeypatch.setattr(weblink, "tiktok_newest", lambda handle, *a, **k: listings.pop(0))
    link = weblink.tiktok_post_link("vtubersclips70", now["t"], wait_s=60, interval_s=12,
                                    sleep=lambda s: now.__setitem__("t", now["t"] + s), clock=lambda: now["t"])
    assert link == "u2"


def test_the_public_profile_never_returns_an_older_video_as_the_new_post(monkeypatch):
    now = {"t": 1_800_000_000.0}
    monkeypatch.setattr(weblink, "tiktok_newest", lambda handle, *a, **k: [
        {"id": "1", "url": "u1", "ts": now["t"] - 7200, "title": ""}])
    link = weblink.tiktok_post_link("vtubersclips70", now["t"], wait_s=30, interval_s=12,
                                    sleep=lambda s: now.__setitem__("t", now["t"] + s), clock=lambda: now["t"])
    assert link is None


# -- 5. a dark screen -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("dump,wakes", [
    ("  mWakefulness=Asleep\n  Display Power: state=OFF", True),
    ("  mWakefulness=Awake\n  Display Power: state=ON", False),
])
def test_the_screen_is_woken_only_when_it_is_off(monkeypatch, dump, wakes):
    woke = []
    phone = SimpleNamespace(shell=lambda cmd, timeout=10: dump)
    import robotapp.spaces as spaces

    monkeypatch.setattr(spaces, "wake_screen_stealth", lambda p, *a, **k: woke.append(p))
    assert base.wake_if_asleep(phone) is wakes
    assert bool(woke) is wakes


# -- the measure itself --------------------------------------------------------------------------------------

def test_the_bench_counts_a_platform_only_when_it_reached_the_last_screen_and_read_its_own_link():
    ok = {"done": "dry_run", "reason": None, "steps": {}, "probe": {"ok": True, "url": "u", "match": True, "s": 5, "error": None}}
    assert bench.judge(ok, True) == (True, "")
    assert bench.judge({**ok, "done": "failed_before_post"}, True)[0] is False
    assert bench.judge({**ok, "probe": None}, True)[0] is False                       # a probe that did not run
    assert bench.judge({**ok, "probe": {**ok["probe"], "match": False}}, True)[0] is False   # not this account's post
    assert bench.judge({**ok, "probe": {**ok["probe"], "ok": False}}, True)[0] is False
    assert bench.judge({**ok, "probe": None}, False) == (True, "")                    # probe off: dry run only


def test_the_bench_refuses_the_live_window_and_the_run_up_to_it():
    from datetime import datetime

    d = lambda h, m: datetime(2026, 12, 14, h, m)
    assert bench.in_blocked_band(d(5, 31)) and bench.in_blocked_band(d(9, 59))
    assert not bench.in_blocked_band(d(10, 0)) and not bench.in_blocked_band(d(4, 0), lead_min=15)
    assert bench.in_blocked_band(d(5, 20), lead_min=15)          # a 15 min sitting would run into 05:30


def test_the_bench_reads_step_times_and_results_from_the_sitting_events():
    lines = [
        '{"t": "step", "job": "j", "post": "j-yo", "n": 1, "of": 3, "name": "start"}',
        '{"t": "step", "job": "j", "n": 1, "of": 12, "name": "open app", "ms": 0}',
        '{"t": "step", "job": "j", "n": 2, "of": 12, "name": "check channel", "ms": 5000}',
        '{"t": "done", "post": "j-yo", "platform": "youtube", "outcome": "dry_run", "reason": "x"}',
        '{"t": "link_probe", "post": "j-yo", "platform": "youtube", "ok": true, "url": "u", "match": true, "s": 20.0, "error": null}',
        "not json",
    ]
    yt = bench.parse_events(lines)["platforms"]["youtube"]
    assert yt["done"] == "dry_run" and yt["steps"] == {"open app": 5.0} and yt["probe"]["ok"] is True


# -- the catalogue --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("platform,event,reason,expected", [
    ("youtube", "unsure_after_post", "posted, link not readable: waited 20s for 'share sheet'", "yt_link_share_sheet"),
    ("instagram", "unsure_after_post", "posted, link not readable: the Reel's menu (...) is not on screen", "ig_link_menu"),
    ("instagram", "unsure_after_post", "share pressed, not confirmed: step 'wait for shared' failed: the share did not finish", "ig_share_unconfirmed"),
    ("tiktok", "unsure_after_post", "post pressed, upload not confirmed: the upload overlay did not finish", "tt_post_unconfirmed"),
    ("tiktok", "failed_before_post", "TikTok did not reach its home screen in 90 s", "home_not_reached"),
    ("youtube", "failed_before_post", "YouTube shows no account name (not signed in?)", "signed_out"),
])
def test_the_catalogue_puts_each_journal_reason_in_its_class(platform, event, reason, expected):
    assert classify(platform, event, reason) == expected
    assert expected in CLASSES


# -- 6. the VPN is proven right before the press ---------------------------------------------------------------

def _gate_poster(user: int, ensure):
    from robotapp.post import youtube as yt

    return yt.YouTubePoster(FakePhone(guard=fake_guard()), SimpleNamespace(), Journal(Path(":memory:")), "job",
                            user=user, ensure_vpn=ensure)


def test_a_dead_vpn_before_the_post_stops_the_sitting_before_any_press(monkeypatch):
    monkeypatch.setattr(base, "bring_app_to_front", lambda *a, **k: None)
    calls = []
    p = _gate_poster(11, lambda: calls.append("ensure") or False)
    with pytest.raises(RuntimeError, match="nothing was pressed"):
        p._vpn_gate()
    assert calls == ["ensure"]


def test_a_vpn_that_is_up_lets_the_press_go_on_and_the_app_is_brought_back_from_sfa(monkeypatch):
    fronts = []
    monkeypatch.setattr(base, "bring_app_to_front", lambda phone, pkg, user: fronts.append((pkg, user)))
    p = _gate_poster(11, lambda: True)
    p.phone.fore_app = lambda: ("io.nekohasekai.sfa", "x")
    p._vpn_gate()
    assert fronts == [(p.package, 11)]


def test_the_vpn_gate_never_relaunches_the_app_over_a_play_sheet(monkeypatch):
    """[NFP] 2026-12-13 17:25: the Play "download additional files" sheet was in front of the TikTok editor; the gate
    relaunched TikTok, which threw the editor away (the feed was left, "Post button is not visible")."""
    fronts = []
    monkeypatch.setattr(base, "bring_app_to_front", lambda phone, pkg, user: fronts.append((pkg, user)))
    p = _gate_poster(11, lambda: True)
    p.phone.fore_app = lambda: ("com.android.vending", "x")
    p._vpn_gate()
    assert fronts == []


def test_the_owner_user_has_no_vpn_gate(monkeypatch):
    monkeypatch.setattr(base, "bring_app_to_front", lambda *a, **k: None)
    called = []
    _gate_poster(0, lambda: called.append(1) or False)._vpn_gate()
    assert called == []


# --- heat: the 2026-12-13 bench spent 12 of 21 minutes cooling a phone that was hot all over ----------------------


class _HotPhone(FakePhone):
    """A phone whose temperature the test sets; `cool_by` is how much one poll lowers it."""

    def __init__(self, start_c: float, cool_by: float):
        super().__init__(guard=fake_guard())
        self.temp_c = start_c
        self.cool_by = cool_by
        self.polls = 0

    def battery(self):
        self.polls += 1
        self.temp_c -= self.cool_by
        return SimpleNamespace(level=70, temperature_c=self.temp_c, status="discharging", charging=False)


def test_cooling_stops_waiting_when_the_phone_is_no_longer_cooling():
    from robotapp import cli

    phone = _HotPhone(44.8, 0.0)
    events: list[dict] = []
    cli._cool_secondary_space(phone, 11, None, events.append, poll_s=0.0, sleep=lambda s: None)
    assert phone.polls <= 6, "a flat reading must end the wait after about one minute, not six"
    assert any("no longer cooling" in str(e.get("name")) for e in events)


def test_cooling_keeps_waiting_while_the_phone_still_falls_and_ends_at_the_target():
    from robotapp import cli

    phone = _HotPhone(44.0, 0.5)
    events: list[dict] = []
    cli._cool_secondary_space(phone, 11, None, events.append, poll_s=0.0, sleep=lambda s: None)
    assert phone.temp_c <= 38.8
    assert not any("no longer cooling" in str(e.get("name")) for e in events)


def test_a_cooling_that_did_not_help_is_not_repeated_for_the_next_post(rig, monkeypatch):
    """[NFP] 2026-12-13: the phone stayed at 44 C after each cooling; each one cost the VPN and a rebuild."""
    from robotapp import cli, sitting as sitting_module
    from robotapp.post.base import PostResult
    from tests import test_sitting_rule6 as rule6

    tmp_path, journal = rig
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    sitting = rule6._sitting(tmp_path, platforms=("tiktok", "youtube", "instagram"))
    phone = FakePhone(guard=fake_guard())
    phone.battery_temp = 440
    phone.current = 10
    phone.user_rows = ["Users:", "\tUserInfo{0:Owner:c13} running", "\tUserInfo{10:Speed Clips:410} running"]
    for i, plat in enumerate(("tiktok", "youtube", "instagram")):
        rule6._Poster.script[f"up{i}"] = PostResult(f"up{i}", plat, "dry_run")
    ev: list[dict] = []
    cooled: list[int] = []

    def cool():
        cooled.append(1)
        return None

    sitting_module.run(sitting, phone, FakeScreen(), journal, None, ev.append, dry_run=True,
                       incidents_dir=tmp_path / "incidents", cool_space=cool)
    assert len(cooled) == 1, str(ev)[:900]


def test_the_apps_of_a_sitting_are_put_in_the_active_standby_bucket_of_their_own_space_only():
    from robotapp import vpn

    phone = FakePhone(guard=fake_guard())
    done = vpn.keep_active(phone, 11, (vpn.SFA_PACKAGE, "com.instagram.android", ""))
    assert done == [vpn.SFA_PACKAGE, "com.instagram.android"]
    assert phone.commands.count(f"am set-standby-bucket --user 11 {vpn.SFA_PACKAGE} active") == 1
    assert all("--user 11 " in c for c in phone.commands if "set-standby-bucket" in c)


def test_the_instagram_editor_waits_out_the_processing_screen(monkeypatch):
    """[NFP] 2026-12-14 10:28: "Processing..." (no Next) lasted ~20 s; the poster left the editor after 0.7 s."""
    p = ig.InstagramPoster(FakePhone(guard=fake_guard()), SimpleNamespace(), Journal(Path(":memory:")), "job", user=11)
    caption = [el(text="Write a caption...", bounds=(0, 100, 900, 300))]
    processing = [el(text="Processing\u2026")]
    polls = []

    def fake_poll(screen, fn, timeout_s=0, **kw):
        polls.append(timeout_s)
        return caption   # the processing screen ended

    monkeypatch.setattr(ig, "poll_elements", fake_poll)
    monkeypatch.setattr(ig.time, "sleep", lambda s: None)
    seq = iter([processing])
    monkeypatch.setattr(p, "_screen_past_sheets", lambda initial_elements=None: initial_elements or next(seq, caption))
    monkeypatch.setattr(p, "_add_sound_if_asked", lambda spec: None)
    monkeypatch.setattr(ig.CAPTION, "matches", lambda els: any((e.text or "").startswith("Write a caption") for e in els))
    p._editor_to_caption(SimpleNamespace(sound=None))
    assert polls == [45.0]
