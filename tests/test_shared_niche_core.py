"""Tests for the standalone shared pure-Python niche module (robotapp/warmup/niche_core.py)."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

from robotapp.warmup import creators, learned_creators, niche_core, niche_extract, plan, rules


def test_niche_core_is_pure_stdlib_standalone() -> None:
    """niche_core.py must use only the Python stdlib so ClipMaker can vendor it verbatim."""
    path = Path(niche_core.__file__)
    tree = ast.parse(path.read_text(encoding="utf-8"))
    stdlib = set(sys.stdlib_module_names)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0, f"relative import forbidden in niche_core.py: {ast.dump(node)}"
            root = (node.module or "").split(".", 1)[0]
            assert root in stdlib, f"non-stdlib import in niche_core.py: {node.module}"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                assert root in stdlib, f"non-stdlib import in niche_core.py: {alias.name}"


def test_robotapp_modules_delegate_to_niche_core() -> None:
    assert creators.is_niche is niche_core.is_niche
    assert creators.niche_reason is niche_core.niche_reason
    assert creators.niche_terms is niche_core.niche_terms
    assert creators.BRANDS is niche_core.BRANDS
    assert plan.niche_match is niche_core.niche_match
    assert plan.normalize_niche_text is niche_core.normalize_niche_text
    assert plan.norm_handle is niche_core.norm_handle
    assert niche_extract.NicheSignals is niche_core.NicheSignals
    assert niche_extract.merge_niche_signals is niche_core.merge_niche_signals
    assert rules.rule("niche_watch_factor") == (0.70, 1.30)
    assert rules.rule("feed_off_niche_skip_s") == (1.5, 3.0)


def test_off_limits_brand_blocked_even_with_extra_keywords_and_learned_handles() -> None:
    for bad in ("a71775cde9e44208b00c71b2be00fdce", "a71775cd", "gta6", "GTA 6 Clips"):
        assert niche_core.is_off_limits_brand(bad)
        assert niche_core.niche_terms(bad, ["gta6", "rockstar"]) == set()
        assert not niche_core.is_niche(
            "gta6 trailer",
            bad,
            ["gta6"],
            creator_handle="rockstar",
            learned_handles={"rockstar"},
            ocr_text="gta6",
        )


def test_norm_handle_strips_bidi_and_verified_badge_marker() -> None:
    assert niche_core.norm_handle("\u200e@vtubersclips70\u2069") == "vtubersclips70"
    assert niche_core.norm_handle("@hololive_official\ufffc") == "hololive_official"
    assert niche_core.is_own_account("\u200e@vtubersclips70\u2069", {"vtubersclips70"})


def test_build_niche_signals_and_static_learned_promotion_and_corrupt_store_guard(tmp_path: Path) -> None:
    sig = niche_core.build_niche_signals(
        handles=["@randomvtubersclip"],
        display_name="Random Vtuber Clip",
        audio="Mori Calliope - Track",
        caption="Miko singing #hololive",
    )
    assert sig.primary_handle == "@randomvtubersclip"
    assert niche_core.is_niche(sig.text, "vtubers", creator_handle=sig.primary_handle)

    store = tmp_path / "learned_creators.json"
    for idx in range(3):
        promoted = niche_core.observe_static_niche_clip(
            "vtubers",
            "instagram",
            creator="@clipper_xyz",
            caption=f"Clip {idx} #hololive",
            clip_id=f"c{idx}",
            path=store,
        )
        assert promoted is (idx == 2)
    assert learned_creators.load_learned_handles("vtubers", platform="instagram", path=store) == {"clipper_xyz"}

    # A corrupt/unreadable existing file must never be overwritten with an empty store.
    store.write_text("{corrupt json", encoding="utf-8")
    assert (
        niche_core.observe_matched_clip(
            "vtubers", "instagram", "@other_clipper", "c99", min_clips=1, path=store
        )
        is False
    )
    assert store.read_text(encoding="utf-8") == "{corrupt json"
