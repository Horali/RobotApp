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
