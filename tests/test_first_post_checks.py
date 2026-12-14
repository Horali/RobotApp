from types import SimpleNamespace

import pytest

from robotapp.ui import Element, U2Screen
from robotapp.warmup.base import WarmupSpec
from robotapp.warmup.first_post import (
    S11_GATE_REPAIRS_ENV,
    PhoneGateReader,
    _tiktok_studio_state,
    account_health,
    feed_sample,
)
from robotapp.warmup.instagram import reel_metadata
from robotapp.warmup.plan import stable_target_id


def health(platform, *labels):
    return account_health(platform, [Element(text=label) for label in labels])


@pytest.fixture
def s11_repairs(monkeypatch):
    monkeypatch.setenv(S11_GATE_REPAIRS_ENV, "1")


def test_status_requires_page_and_explicit_result():
    assert health("instagram", "No restrictions") == ""
    assert health("instagram", "Account Status", "Removed content", "Features you can't use") == ""
    assert health("instagram", "Account Status", "Your account is in good standing") == "clean"
    assert health("instagram", "Account Status", "Restrictions found", "No restrictions") == "restricted"
    assert health("tiktok", "Account Check", "Checking...") == ""
    assert health("tiktok", "Account Check", "No issues found") == "clean"
    assert health("tiktok", "Account Check", "Issues found") == "restricted"


def test_feed_takes_next_twenty_and_stops_if_a_swipe_did_not_move():
    items = iter({"id": str(n), "text": f"clip {n}"} for n in range(25))
    assert [item["id"] for item in feed_sample(lambda: next(items), lambda: True)] == list(map(str, range(20)))
    one = {"id": "same", "text": "clip"}
    assert feed_sample(lambda: one, lambda: True) == [one]
    assert feed_sample(lambda: None, lambda: True) == []


def test_first_post_check_spec_is_opt_in():
    spec = {"proto": 1, "job_id": "gate", "platform": "instagram", "profile_id": "p", "user": 11}
    assert WarmupSpec.from_json(spec).first_post_checks is None
    assert WarmupSpec.from_json({**spec, "first_post_checks": {"expected_likes": ["a", "b"]}}).first_post_checks == {
        "expected_likes": ["a", "b"],
    }


def _ig_reel_elements(creator: str, caption: str, *, include_player: bool = True, player_author: str | None = None):
    els = [
        Element(text="Home", bounds=(0, 2200, 200, 2340), clickable=True),
        Element(text="Reels", bounds=(216, 2200, 432, 2340), clickable=True),
        Element(text="Message", bounds=(432, 2200, 648, 2340), clickable=True),
        Element(text="Search and explore", bounds=(648, 2200, 864, 2340), clickable=True),
        Element(desc=f"Profile picture of {creator}", bounds=(40, 1800, 120, 1880)),
        Element(
            text=f"{creator}, Verified",
            resource_id="com.instagram.android:id/clips_author_username",
            bounds=(140, 1820, 500, 1880),
        ),
        Element(
            text=caption,
            resource_id="com.instagram.android:id/clips_caption_text",
            bounds=(40, 1900, 900, 2020),
        ),
    ]
    if include_player:
        who = creator if player_author is None else player_author
        els.insert(
            0,
            Element(
                desc=f"Reel by {who}. Double tap to play or pause.",
                resource_id="com.instagram.android:id/clips_video_container",
                bounds=(0, 108, 1080, 2196),
            ),
        )
    return els


def test_reel_metadata_strict_player_and_caption_chrome_filtering():
    assert reel_metadata(_ig_reel_elements("adigracee", "Cute hololive clip... See more")) == (
        "adigracee",
        "Cute hololive clip",
    )
    assert reel_metadata(_ig_reel_elements("adigracee", "See more")) == ("adigracee", "")
    assert reel_metadata(_ig_reel_elements("Discover", "Plan ahead", include_player=False)) == ("", "")
    assert reel_metadata(_ig_reel_elements("adigracee", "Clip", player_author="someone_else")) == ("", "")


class _StubGateEnv:
    def __init__(self, platform: str, frames: list[list[Element]], *, extract_meta=None):
        self.platform = platform
        self.frames = list(frames)
        self.idx = 0
        self.taps: list[str] = []
        self.swipes = 0
        self.backs = 0
        self._extract_meta_fn = extract_meta or (lambda _els: ("", ""))
        self.screen = self
        self.driver = self
        self.spec = SimpleNamespace(platform=platform, account_handle="vtubersclips70")
        self.poster = SimpleNamespace(_back_to_feed=lambda: True, _tap_nav=self._tap_nav)
        self.worker = self

    def size(self):
        return (1080, 2460)

    def elements(self):
        return self.frames[min(self.idx, len(self.frames) - 1)]

    def _tap_nav(self, label: str) -> bool:
        self.taps.append(f"nav:{label}")
        return True

    def check_environment(self, _els=None):
        return None

    def pause(self, _s: float):
        return None

    def sleep(self, _s: float):
        return None

    def safe_tap(self, el: Element) -> bool:
        self.taps.append((el.text or el.desc or "").strip())
        if self.idx + 1 < len(self.frames):
            self.idx += 1
        return True

    def swipe_next_feed_item(self):
        self.swipes += 1
        if self.idx + 1 < len(self.frames):
            self.idx += 1

    def press_back(self):
        self.backs += 1
        if self.idx + 1 < len(self.frames):
            self.idx += 1

    def _extract_meta(self, els):
        return self._extract_meta_fn(els)


def _seq_elements(seq: list[list[Element]]):
    pos = {"i": 0}

    def _next():
        cur = seq[min(pos["i"], len(seq) - 1)]
        pos["i"] += 1
        return cur

    return _next


def test_ig_feed_retries_blank_and_duplicate_on_same_reel_and_stops_on_unreadable(s11_repairs):
    reels_nav = [Element(text="Reels", bounds=(216, 2200, 432, 2340), clickable=True)]
    r0 = _ig_reel_elements("creator0", "vtuber clip 0")
    r1 = _ig_reel_elements("creator1", "vtuber clip 1")
    env = _StubGateEnv("instagram", [reels_nav, r0, r0, [], r1])
    read_seq = [
        reels_nav,
        r0,        # item 0 read 0
        r0, [], r1,  # item 1: duplicate r0, blank, then r1 loads!
        [], [], [], [],  # item 2: permanently blank -> retries exhausted, must stop (not skip!)
        _ig_reel_elements("creator3", "should never be reached"),
    ]
    env.elements = _seq_elements(read_seq)
    env.swipe_next_feed_item = lambda: setattr(env, "swipes", env.swipes + 1)
    reader = PhoneGateReader(env)
    got = reader.feed()
    assert [x["text"] for x in got] == ["creator0 vtuber clip 0", "creator1 vtuber clip 1"]


def test_ig_feed_stops_on_repeated_same_author_without_caption(s11_repairs):
    reels_nav = [Element(text="Reels", bounds=(216, 2200, 432, 2340), clickable=True)]
    same = _ig_reel_elements("samecreator", "See more")
    env = _StubGateEnv("instagram", [reels_nav])
    read_seq = [reels_nav, same] + [same] * 10
    env.elements = _seq_elements(read_seq)
    env.swipe_next_feed_item = lambda: setattr(env, "swipes", env.swipes + 1)
    got = PhoneGateReader(env).feed()
    assert got == []
    assert env.swipes == 0


def test_likes_preserves_old_liked_item_ids_via_extract_meta():
    profile_els = [Element(text="Edit profile", bounds=(40, 600, 500, 680), clickable=True),
                   Element(desc="Options", bounds=(950, 120, 1050, 220), clickable=True)]
    menu_els = [Element(text="Your activity", bounds=(100, 500, 700, 580), clickable=True)]
    activity_els = [Element(text="Likes", bounds=(100, 500, 700, 580), clickable=True)]
    likes_grid = [
        Element(desc="Reel by holofan1", bounds=(10, 400, 350, 800), clickable=True),
        Element(desc="Reel by holofan2", bounds=(360, 400, 700, 800), clickable=True),
    ]
    v1 = [Element(text="holofan1", bounds=(40, 1800, 400, 1860))]
    v2 = [Element(text="holofan2", bounds=(40, 1800, 400, 1860))]
    frames = [profile_els, menu_els, activity_els, likes_grid, v1, likes_grid, v2]
    env = _StubGateEnv(
        "instagram",
        frames,
        extract_meta=lambda els: (els[0].text, f"caption for {els[0].text}"),
    )
    k1 = stable_target_id("instagram", "holofan1", "caption for holofan1")
    k2 = stable_target_id("instagram", "holofan2", "caption for holofan2")
    assert PhoneGateReader(env).likes([k1, k2]) == {"observed": sorted([k1, k2])}


def test_tiktok_health_profile_menu_waits_for_studio_and_reads_account_check(s11_repairs):
    profile = [
        Element(desc="Profile menu", bounds=(954, 132, 1056, 240), clickable=True),
        Element(text="@vtubersclips70", bounds=(36, 406, 332, 451)),
    ]
    sheet = [Element(text="TikTok Studio", bounds=(360, 944, 671, 1004), clickable=True)]
    studio_loading = [
        Element(text="TikTok Studio", desc="TikTok Studio", bounds=(373, 153, 708, 219)),
        Element(text="Posts", bounds=(78, 264, 523, 384)),
        Element(desc="LIVE", bounds=(553, 264, 1032, 384), clickable=True),
    ]
    studio_tools = studio_loading + [Element(text="More tools", bounds=(40, 500, 400, 560))]
    studio_check = studio_tools + [Element(text="Account check", bounds=(40, 900, 600, 980), clickable=True)]
    acct_clean = [Element(text="Account Check", bounds=(40, 150, 500, 220)), Element(text="No issues found", bounds=(40, 400, 600, 460))]
    seq = [
        profile,     # profile() check
        profile,     # tap("Profile menu")
        sheet,       # tap("TikTok Studio")
        studio_loading,  # poll 0 -> loading
        studio_tools,    # poll 1 -> ready!
        studio_tools,    # scroll_to attempt 0 -> not found -> swipe
        studio_check,    # scroll_to attempt 1 -> taps Account check
        acct_clean,      # account_health read
    ]

    env = _StubGateEnv("tiktok", seq)
    env.elements = _seq_elements(seq)
    env.safe_tap = lambda el: (env.taps.append((el.text or el.desc or "").strip()), True)[1]
    env.swipe_next_feed_item = lambda: setattr(env, "swipes", env.swipes + 1)
    assert PhoneGateReader(env).health() == "clean"
    assert env.swipes == 1

    seq_res = list(seq[:-1]) + [[Element(text="Account Check", bounds=(40, 150, 500, 220)), Element(text="Issues found", bounds=(40, 400, 600, 460))]]
    env.elements = _seq_elements(seq_res)
    assert PhoneGateReader(env).health() == "restricted"


def test_tiktok_health_aborts_zero_swipes_on_studio_promo_or_blank(s11_repairs):
    profile = [
        Element(desc="Profile menu", bounds=(954, 132, 1056, 240), clickable=True),
        Element(text="@vtubersclips70", bounds=(36, 406, 332, 451)),
    ]
    sheet = [Element(text="TikTok Studio", bounds=(360, 944, 671, 1004), clickable=True)]
    studio_promo = [
        Element(text="TikTok Studio", desc="TikTok Studio", bounds=(373, 153, 708, 219)),
        Element(text="Posts", bounds=(78, 264, 523, 384)),
        Element(desc=" Join", bounds=(816, 707, 996, 791)),
        Element(desc=" Join Now", bounds=(725, 935, 996, 1019)),
        Element(desc=" More ways to get paid", bounds=(84, 1103, 996, 1223)),
        Element(desc=" Start creating", bounds=(36, 2277, 1044, 2340)),
    ]
    seq = [profile, profile, sheet, studio_promo]
    env = _StubGateEnv("tiktok", seq)
    env.elements = _seq_elements(seq)
    env.safe_tap = lambda el: (env.taps.append((el.text or el.desc or "").strip()), True)[1]
    assert PhoneGateReader(env).health() == ""
    assert env.swipes == 0

    studio_blank = [Element(text="TikTok Studio", desc="TikTok Studio", bounds=(373, 153, 708, 219)), Element(text="Posts", bounds=(78, 264, 523, 384))]
    seq_blank = [profile, profile, sheet] + [studio_blank] * 8
    env.swipes = 0
    env.elements = _seq_elements(seq_blank)
    assert PhoneGateReader(env).health() == ""
    assert env.swipes == 0


def test_reel_metadata_reads_ig456_caption_component_child():
    base = [
        Element(
            desc="Reel by nicollepahola. Double tap to play or pause.",
            resource_id="com.instagram.android:id/clips_video_container",
            bounds=(0, 108, 1080, 2196),
        ),
        Element(
            text="nicollepahola",
            resource_id="com.instagram.android:id/clips_author_username",
            bounds=(156, 1950, 464, 2004),
        ),
        Element(
            resource_id="com.instagram.android:id/clips_caption_component",
            bounds=(48, 2041, 924, 2124),
        ),
    ]
    assert reel_metadata(base + [Element(desc="IS ETERNAL \u2026", bounds=(48, 2053, 924, 2124), clickable=True)]) == (
        "nicollepahola",
        "IS ETERNAL \u2026",
    )
    assert reel_metadata(base + [Element(desc="See more", bounds=(48, 2053, 924, 2124), clickable=True)]) == (
        "nicollepahola",
        "",
    )


def test_feed_sample_retry_advance_recovers_snapback_but_stops_on_unreadable():
    i0 = {"id": "in:a:1", "text": "a cap0"}
    i1 = {"id": "in:b:2", "text": "b cap1"}
    reads = iter([i0, i0, i0, i1])
    advances = {"n": 0}

    def _adv():
        advances["n"] += 1
        return True

    assert feed_sample(lambda: next(reads), _adv, limit=2, retries=1, retry_advance=2) == [i0, i1]
    assert advances["n"] == 2

    reads2 = iter([i0, None, i1])
    advances["n"] = 0
    assert feed_sample(lambda: next(reads2), _adv, limit=5, retries=0, retry_advance=2) == [i0]
    assert advances["n"] == 1


def test_tiktok_studio_state_drawer_vs_studio_and_health_retry(s11_repairs):
    drawer = [
        Element(desc="Profile menu", bounds=(36, 132, 138, 240), clickable=True),
        Element(text="Balance", bounds=(360, 254, 541, 314)),
        Element(text="Activity center", bounds=(360, 437, 697, 497)),
        Element(text="TikTok Studio", bounds=(360, 944, 671, 1004)),
        Element(text="Settings and privacy", bounds=(360, 1127, 828, 1187)),
    ]
    assert _tiktok_studio_state(drawer) == "off_surface"

    profile = [
        Element(desc="Profile menu", bounds=(954, 132, 1056, 240), clickable=True),
        Element(text="@vtubersclips70", bounds=(36, 406, 332, 451)),
    ]
    studio_tools = [
        Element(text="TikTok Studio", desc="TikTok Studio", bounds=(373, 153, 708, 219)),
        Element(text="Posts", bounds=(78, 264, 523, 384)),
        Element(text="More tools", bounds=(40, 500, 400, 560)),
    ]
    studio_check = studio_tools + [Element(text="Account check", bounds=(40, 900, 600, 980), clickable=True)]
    acct_clean = [Element(text="Account Check", bounds=(40, 150, 500, 220)), Element(text="No issues found", bounds=(40, 400, 600, 460))]
    seq = [
        profile,
        profile,
        drawer,        # tap("TikTok Studio")
        drawer,        # poll 0 still on drawer -> retries tap("TikTok Studio")
        drawer,        # tap("TikTok Studio") reads drawer before tapping
        studio_tools,  # post-retry read shows Studio ready!
        studio_check,  # scroll_to finds Account check
        acct_clean,    # explicit result
    ]
    env = _StubGateEnv("tiktok", seq)
    env.elements = _seq_elements(seq)
    env.safe_tap = lambda el: (env.taps.append((el.text or el.desc or "").strip()), True)[1]
    assert PhoneGateReader(env).health() == "clean"
    assert env.taps.count("TikTok Studio") == 2


def test_reel_metadata_extracts_collab_primary_author_and_rejects_mismatch():
    container = Element(
        desc="Reel by macistarmiotto. Double tap to play or pause.",
        resource_id="com.instagram.android:id/clips_video_container",
        bounds=(0, 108, 1080, 2196),
    )
    cap_box = Element(resource_id="com.instagram.android:id/clips_caption_component", bounds=(48, 2041, 924, 2124))
    cap_child = Element(desc="Thank you Jesus", bounds=(48, 2053, 924, 2124), clickable=True)
    collab = Element(
        text="macistarmiotto and thesohns_",
        desc="macistarmiotto and thesohns_",
        resource_id="com.instagram.android:id/clips_author_username",
        bounds=(156, 1926, 661, 2029),
    )
    assert reel_metadata([container, collab, cap_box, cap_child]) == ("macistarmiotto", "Thank you Jesus")

    others = Element(
        desc="Reel by alice. Double tap to play or pause.",
        resource_id="com.instagram.android:id/clips_media_component",
        bounds=(0, 108, 1080, 2196),
    )
    others_author = Element(
        text="alice and 2 others",
        resource_id="com.instagram.android:id/clips_author_username",
        bounds=(156, 1926, 661, 2029),
    )
    assert reel_metadata([others, others_author, cap_box, Element(desc="collab", bounds=(48, 2053, 924, 2124))]) == (
        "alice",
        "collab",
    )

    comma_author = Element(
        text="alice, @bob",
        resource_id="com.instagram.android:id/clips_author_username",
        bounds=(156, 1926, 661, 2029),
    )
    assert reel_metadata([others, comma_author]) == ("alice", "")

    mismatch = Element(
        desc="Reel by someoneelse. Double tap to play or pause.",
        resource_id="com.instagram.android:id/clips_video_container",
        bounds=(0, 108, 1080, 2196),
    )
    assert reel_metadata([mismatch, collab, cap_box, cap_child]) == ("", "")

    prose = Element(
        text="Thank you Jesus for the most beautiful love",
        resource_id="com.instagram.android:id/clips_author_username",
        bounds=(156, 1926, 661, 2029),
    )
    assert reel_metadata([container, prose, cap_box, cap_child]) == ("", "")





@pytest.mark.parametrize("flag", [None, "yes"])
def test_default_ig_feed_keeps_original_reader_and_stops_on_blank(monkeypatch, flag):
    if flag is None:
        monkeypatch.delenv(S11_GATE_REPAIRS_ENV, raising=False)
    else:
        monkeypatch.setenv(S11_GATE_REPAIRS_ENV, flag)
    reels_nav = [Element(text="Reels", bounds=(216, 2200, 432, 2340), clickable=True)]
    clip = [Element(text="Complete legacy metadata")]
    env = _StubGateEnv(
        "instagram", [reels_nav, clip, [], clip],
        extract_meta=lambda elements: ("creator", "clip") if elements else ("", ""),
    )
    assert [item["text"] for item in PhoneGateReader(env).feed()] == ["creator clip"]
    assert env.swipes == 1


def test_default_tiktok_health_does_not_use_studio_or_ocr_retry(monkeypatch):
    monkeypatch.delenv(S11_GATE_REPAIRS_ENV, raising=False)
    profile = [
        Element(text="Edit profile"),
        Element(desc="Menu", bounds=(954, 132, 1056, 240)),
    ]
    sheet = [Element(text="TikTok Studio")]
    loading = [Element(text="TikTok Studio"), Element(text="Posts")]
    env = _StubGateEnv("tiktok", [profile, sheet, loading])
    assert PhoneGateReader(env).health() == ""
    assert env.taps == ["nav:Profile", "Menu", "TikTok Studio"]


def test_s11_studio_stops_before_opening_profile_menu_on_wrong_handle(s11_repairs):
    profile = [
        Element(desc="Profile menu", bounds=(954, 132, 1056, 240), clickable=True),
        Element(text="@someone_else", bounds=(36, 406, 332, 451)),
    ]
    env = _StubGateEnv("tiktok", [profile])
    assert PhoneGateReader(env).health() == ""
    assert env.taps == ["nav:Profile"]


def test_studio_account_result_requires_a_separate_account_check_page(s11_repairs):
    env = _StubGateEnv("tiktok", [[]])
    reader = PhoneGateReader(env)
    title = Element(text="Account Check", bounds=(40, 150, 500, 220))
    clean = Element(text="No issues found")
    assert reader._tiktok_account_check_result([title, clean, Element(text="TikTok Studio")]) == ""
    assert reader._tiktok_account_check_result([title, clean, Element(text="Balance")]) == ""
    assert reader._tiktok_account_check_result([clean]) == ""
    assert reader._tiktok_account_check_result([title, clean]) == "clean"


def test_retry_does_not_swipe_again_after_ambiguous_duplicate_reads():
    first = {"id": "first"}
    reads = iter([first, None, first])
    assert feed_sample(lambda: next(reads), lambda: True, retries=1, retry_advance=2) == [first]


def test_u2_ocr_runs_only_when_the_caller_requests_it(monkeypatch):
    monkeypatch.delenv(S11_GATE_REPAIRS_ENV, raising=False)
    screen = U2Screen(None)
    monkeypatch.setattr(screen, "_read_elements_once", lambda: [])
    ocr = [Element(text="Account check", resource_id="vision:ocr")]
    monkeypatch.setattr(screen, "_ocr_elements", lambda: ocr)
    assert screen.elements() == []
    assert screen.elements(force_ocr=True) == ocr
