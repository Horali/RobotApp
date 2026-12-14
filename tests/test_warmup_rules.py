"""Warmup fix S2 (2026-12-13): one rules module, skip/watch plan, niche lists, write gate and caps."""

from __future__ import annotations

import ast
from pathlib import Path

from robotapp.warmup import rules


def test_every_rule_has_a_value_and_a_source() -> None:
    for name, entry in rules.RULES.items():
        assert "value" in entry, name
        src = str(entry.get("src") or "")
        assert src, name
        assert "Recipe:" in src or "default (no research)" in src, f"{name}: cite a line or say it is a default"


def test_rules_module_is_standalone_for_the_laptop_copy() -> None:
    tree = ast.parse(Path(rules.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0 and not (node.module or "").startswith("robotapp"), "rules.py must stay standalone"
        if isinstance(node, ast.Import):
            assert all(not a.name.startswith("robotapp") for a in node.names)


def test_research_numbers() -> None:
    assert 0.60 <= rules.rule("niche_full_watch_ratio") <= 0.70
    assert 0.15 <= rules.rule("niche_rewatch_probability") <= 0.25
    assert 0.30 <= rules.rule("off_niche_quick_skip_ratio") <= 0.40
    assert rules.rule("off_niche_quick_skip_s") == (1.5, 4.5)
    for platform in rules.PLATFORMS:
        assert 0.70 <= rules.per_platform("min_watch_pct_before_write", platform) <= 0.80
        assert rules.per_platform("gap_s", platform)["comment"] == (60.0, 120.0)
    assert rules.per_platform("gap_s", "tiktok")["like"][0] >= 60.0, "TikTok: never more than 1 like per minute"
    assert rules.rule("max_writes_per_session") == 15
    assert rules.rule("max_comments_per_session") == 1
    assert rules.rule("save_like_ratio") == 0.35


def test_as_dict_is_a_copy() -> None:
    d = rules.as_dict()
    d["max_writes_per_session"]["value"] = 99
    assert rules.rule("max_writes_per_session") == 15


# --- Steps 2-3 and 5: skip rate, full watch, rewatch, clip length ------------------------------------------------
import random  # noqa: E402

from robotapp.warmup.plan import estimate_clip_len_s, plan_item_watch, plan_long_watch_s  # noqa: E402


def _new_account_feed(rng: random.Random, n: int) -> list[str]:
    """A young account's feed: long off-niche runs with a few niche and unreadable clips mixed in."""
    out: list[str] = []
    while len(out) < n:
        out.extend(["off"] * rng.randint(3, 9))
        out.extend(["niche"] * rng.randint(0, 2))
        if rng.random() < 0.2:
            out.append("unknown")
    return out[:n]


def test_off_niche_quick_skip_rate_is_30_to_40_percent() -> None:
    rng = random.Random(11)
    feed = _new_account_feed(rng, 6000)
    streak = 0
    off = skips = 0
    for kind in feed:
        plan = plan_item_watch(rng, kind=kind, est_len_s=34.0, skip_streak=streak)
        if kind == "off":
            off += 1
            if plan.is_skip:
                skips += 1
                assert 1.5 <= plan.watch_s <= 4.5
        else:
            assert not plan.is_skip, f"{kind} clips are never quick-skipped"
        streak = streak + 1 if plan.is_skip else 0
        assert streak <= rules.rule("max_quick_skip_streak")
    assert 0.30 <= skips / off <= 0.40, skips / off


def test_niche_full_watch_and_rewatch_rates() -> None:
    rng = random.Random(5)
    n = 8000
    modes = [plan_item_watch(rng, kind="niche", est_len_s=30.0).mode for _ in range(n)]
    full_or_loop = sum(m in ("full", "rewatch") for m in modes) / n
    loops = sum(m == "rewatch" for m in modes)
    assert 0.60 <= full_or_loop <= 0.70
    assert 0.15 <= loops / sum(m in ("full", "rewatch") for m in modes) <= 0.25
    for _ in range(500):
        plan = plan_item_watch(rng, kind="niche", est_len_s=30.0)
        if plan.mode == "full":
            assert plan.planned_pct >= 1.0
        elif plan.mode == "rewatch":
            assert 1.2 <= plan.planned_pct <= 2.0 + 1e-6
        else:
            assert plan.planned_pct < 1.0


def test_owed_and_unknown_clips_get_a_normal_watch() -> None:
    rng = random.Random(9)
    for kind in ("owed", "unknown"):
        for _ in range(300):
            plan = plan_item_watch(rng, kind=kind, est_len_s=34.0)
            assert plan.mode == "watch" and plan.watch_s >= 0.35 * 34.0 - 0.01


def test_clip_length_estimate() -> None:
    assert estimate_clip_len_s(["0:12 / 0:45"], "tiktok") == (45.0, "ui")
    assert estimate_clip_len_s(["Posted 2:15 ago"], "tiktok") == (38.0, "typical")
    assert estimate_clip_len_s([], "instagram") == (34.0, "typical")
    assert estimate_clip_len_s([], "youtube", test_mode=True) == (6.0, "test")


def test_long_form_watch_is_three_to_five_minutes() -> None:
    rng = random.Random(2)
    for _ in range(200):
        assert 180.0 <= plan_long_watch_s(rng, None) <= 330.0
        assert plan_long_watch_s(rng, 120.0) <= 120.0 * 0.95


# --- Step 4: brand creator lists ----------------------------------------------------------------------------------
from robotapp.fake import FakePhone, fake_warmup_guard  # noqa: E402
from robotapp.warmup import WarmupSessionDriver, WarmupSpec, is_niche, niche_terms, seed_creators  # noqa: E402
from robotapp.warmup.fake_screen import FakeWarmupScreen  # noqa: E402

SPEED = "a271b3cbb90546c8af2c937323f58977"
G2G = "f3a1aa5ae667442fb1f2b799ccad30c7"
GTA6 = "a71775cde9e44208b00c71b2be00fdce"


def test_is_niche_matches_creators_fan_pages_and_keywords() -> None:
    assert is_niche("@ishowspeed he really did that", SPEED)
    assert is_niche("ishowspeedclips speed goes crazy", "a271b3cb")
    assert is_niche("@randomguy kai cenat and speed stream", "Speed Expedia Clips")
    assert not is_niche("@chef_mike easy pasta recipe", SPEED)
    assert not is_niche("", SPEED)
    assert is_niche("@theg2gchannel nba hot takes", G2G)
    # Generic gaming words do not make a clip niche for a sports brand (TT-NICHE-1).
    assert not is_niche("@gamer insane fortnite clutch", G2G, extra_keywords={"fortnite", "nba"})
    assert is_niche("@gamer insane fortnite clutch", SPEED, extra_keywords={"fortnite"})
    # Unknown (new batch) brand: falls back to the persona keywords.
    assert is_niche("best cooking tips", "newbrand01", extra_keywords={"cooking"})
    assert not is_niche("best cooking tips", "newbrand01")


def test_seed_creators_and_off_limits() -> None:
    seeds = seed_creators(SPEED)
    assert seeds[0] == {"name": "IShowSpeed", "handle": "ishowspeed", "role": "main"}
    assert {s["role"] for s in seeds} <= {"main", "fan_page", "related"}
    assert seed_creators("vtubers Clips")[0]["role"] == "main"
    assert seed_creators(GTA6) == [] and not is_niche("gta 6 trailer", GTA6)
    assert niche_terms(GTA6) == set()
    assert seed_creators("nobody") == []


# --- Steps 5-7: watch log, write gate, caps ---------------------------------------------------------------------------


def _driver(platform: str = "instagram", *, day: int = 3, test_mode: bool = False, **targets: int):
    t = {"watch_time_s": 600, "likes": 20, "saves": 6, "follows": 5, "subscribes": 5, "comments": 3}
    t.update(targets)
    spec = WarmupSpec.from_json(
        {
            "proto": 1,
            "job_id": "s2",
            "brand": "Speed Expedia Clips",
            "brand_id": SPEED,
            "user": 11,
            "profile_id": "p-s2",
            "platform": platform,
            "day_index": day,
            "targets": t,
            "niche_keywords": ["speed"],
            "test_mode": test_mode,
        }
    )
    events: list[dict] = []
    drv = WarmupSessionDriver(spec, FakePhone(guard=fake_warmup_guard()), FakeWarmupScreen(spec), events.append,
                              sleep=lambda _s: None, rng=random.Random(4))
    return drv, events


def _watch(drv, pct: float, *, length: float = 30.0, kind: str = "niche", mode: str = "full") -> None:
    drv.begin_item(kind, est_len_s=length, len_src="given", mode=mode)
    drv.watch_slice_loop(length * pct)


def test_spec_uses_the_brand_creator_list() -> None:
    drv, _ = _driver()
    assert "ishowspeed" in drv.spec.niche_keywords and "kaicenat" in drv.spec.niche_keywords
    assert drv.clip_kind("@ishowspeed lol") == "niche"
    assert drv.clip_kind("@chef easy pasta") == "off"
    assert drv.clip_kind("@chef easy pasta", off_owed=1) == "owed"
    assert drv.clip_kind("   ") == "unknown"


def test_write_gate_needs_70_to_80_percent_watched() -> None:
    for platform, need in (("instagram", 0.70), ("tiktok", 0.80), ("youtube", 0.75)):
        drv, _ = _driver(platform)
        _watch(drv, need - 0.06)
        assert not drv.can_write("like"), platform
        assert drv.writes_refused.get("watch_pct") == 1
        drv.watch_slice_loop(30.0 * 0.07)
        assert drv.can_write("like"), platform
    drv, _ = _driver()
    _watch(drv, 0.1, mode="quick_skip")
    assert not drv.can_write("like")
    drv.end_item()
    assert not drv.can_write("follow"), "no open clip -> no write"


def test_long_form_passes_after_three_minutes() -> None:
    drv, _ = _driver("youtube")
    drv.begin_item("niche", long_form=True)  # 10 min typical length
    drv.watch_slice_loop(170.0)
    assert not drv.can_write("like")
    drv.watch_slice_loop(15.0)
    assert drv.can_write("like")


def test_session_cap_comment_cap_and_gaps() -> None:
    drv, _ = _driver("instagram", likes=40, saves=0, follows=0, comments=3)
    likes = 0
    for i in range(80):
        _watch(drv, 1.0)
        if drv.can_write("like"):
            drv.emit_engagement("like", f"t{i}")
            likes += 1
    assert likes == drv.writes == 15, "max 15 writes per session"
    assert drv.writes_refused.get("session_cap")
    assert drv.writes_refused.get("gap_like"), "15-45 s between likes"

    drv, _ = _driver("instagram")
    _watch(drv, 1.0)
    assert drv.can_write("comment")
    drv.emit_engagement("comment", "c1")
    _watch(drv, 1.0)
    assert not drv.can_write("like"), "60-120 s quiet after a comment"
    for _ in range(5):
        _watch(drv, 1.0)
    assert drv.can_write("like")
    assert not drv.can_write("comment"), "max 1 comment per session"
    assert drv.writes_refused.get("comment_cap")


def test_tiktok_never_likes_twice_in_a_minute() -> None:
    drv, _ = _driver("tiktok", likes=10)
    stamps = []
    for i in range(60):
        _watch(drv, 1.0)
        if drv.can_write("like"):
            drv.emit_engagement("like", f"t{i}")
            stamps.append(drv.watch_s)
    assert len(stamps) >= 2
    assert all(b - a >= 60.0 for a, b in zip(stamps, stamps[1:]))


def test_saves_follow_the_likes_done() -> None:
    drv, _ = _driver("instagram", likes=10, saves=3)
    _watch(drv, 1.0)
    assert not drv.can_write("save"), "0 likes done -> no save"
    for i in range(3):
        drv.emit_engagement("like", f"l{i}")
    assert drv.can_write("save")
    drv.emit_engagement("save", "s0")
    assert not drv.can_write("save"), "1 save per ~3 likes (floor(likes * 0.35))"


def test_comment_hearts_count_and_stop_on_zero_write_days() -> None:
    drv, _ = _driver("youtube", day=4, likes=0, saves=0, follows=0, subscribes=0, comments=0)
    _watch(drv, 1.0)
    assert not drv.try_comment_like()
    assert drv.writes_refused.get("zero_write_day")
    drv, _ = _driver("youtube", test_mode=True)
    _watch(drv, 1.0, length=6.0)
    assert drv.try_comment_like()
    drv.note_comment_like()
    assert drv.writes == 1 and drv.comments_liked == 1


def test_caps_apply_in_test_mode_too() -> None:
    drv, _ = _driver("tiktok", test_mode=True, likes=30)
    n = 0
    for i in range(40):
        _watch(drv, 1.0, length=6.0)
        if drv.can_write("like"):
            drv.emit_engagement("like", f"t{i}")
            n += 1
    assert n == 15


def test_day1_clamps() -> None:
    tt, _ = _driver("tiktok", day=1, likes=15, follows=9, saves=5, comments=4)
    assert tt.spec.targets["likes"] == 4 and tt.spec.targets["follows"] == 1
    assert tt.spec.targets["saves"] == 1 and tt.spec.targets["comments"] == 0
    yt, _ = _driver("youtube", day=1)
    assert all(yt.spec.targets[k] == 0 for k in ("likes", "subscribes", "comments", "saves"))
    ig, _ = _driver("instagram", day=1, likes=6)
    assert ig.spec.targets["likes"] == 6, "IG Day 1 follows the owner's New Account mode (IG-WRITE-2)"


def test_watch_items_are_logged_with_their_percent() -> None:
    drv, events = _driver("instagram")
    _watch(drv, 1.0)
    _watch(drv, 0.1, kind="off", mode="quick_skip")
    _watch(drv, 1.5, mode="rewatch")
    res = drv.build_result("done")
    items = [e for e in events if e["t"] == "watch_item"]
    assert len(items) == 3
    assert items[1]["mode"] == "quick_skip" and items[1]["pct"] < 0.2
    assert items[2]["pct"] >= 1.4
    st = res.watch_stats
    assert st["items"] == 3 and st["niche"] == 2 and st["niche_full"] == 2 and st["rewatch"] == 1
    assert st["off_skip_rate"] == 1.0
    assert res.as_event()["watch_stats"]["items"] == 3
