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
