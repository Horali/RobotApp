"""Offline NSF2 end-to-end integration tests: real _run_seed_phase + WatchEvidence + 3-point observer.

Exercises the actual Instagram, TikTok, and YouTube long-session ``_run_seed_phase()``
against the real ``nichebench.WatchEvidence(require_playback_proof=True)``, genuine
3-point ``PlaybackProofObserver`` (in-memory synthetic moving/static/drift frames), and
real ``watch.score()`` on an isolated ``tmp_path`` search ledger.
"""

from __future__ import annotations

import io
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from robotapp.ui import Element
from robotapp.warmup import creators, nichebench as bench
from robotapp.warmup.instagram import InstagramWarmup
from robotapp.warmup.replay_screen import SimClock
from robotapp.warmup.tiktok import TikTokWarmup
from robotapp.warmup.youtube import YouTubeWarmup

from test_nsf2_instagram import (
    ROBOCO,
    _LongSessionIgScreen,
    _make_driver as _make_ig_driver,
    _reel_frame,
)
from test_nsf2_playback_proof import _make_scene_frame
from test_nsf2_tiktok import (
    _TikTokLongSessionScreen,
    _make_tt_driver,
)
from test_nsf2_verified_continuation import (
    _BASE_WALL,
    _BuiltSession,
    _build_session,
    _ledger_entries,
)
from test_nsf2_youtube import (
    _YouTubeLongSessionScreen,
    _make_driver as _make_yt_driver,
)

_ITEMS = 14


def _encode_png(phase: int) -> bytes:
    buf = io.BytesIO()
    _make_scene_frame(phase).save(buf, format="PNG")
    return buf.getvalue()


_MOVING_PNGS: tuple[bytes, bytes, bytes] = (
    _encode_png(1),
    _encode_png(2),
    _encode_png(3),
)
_STATIC_PNG: bytes = _MOVING_PNGS[0]


def _attach_in_memory_frames(
    phone: Any,
    watch: bench.WatchEvidence,
    *,
    static_watches: set[int] | None = None,
    all_static: bool = False,
) -> dict[str, int]:
    """Attach an in-memory ``screencap_bytes`` source synced to the real 3-point observer."""
    static_set = set(static_watches or ())
    state: dict[str, int] = {"calls": 0, "last_seq": 0, "stage_idx": 0}

    def screencap_bytes() -> bytes:
        seq = int(watch.proof_observer._watch_seq)
        if seq != state["last_seq"]:
            state["last_seq"] = seq
            state["stage_idx"] = 0
        else:
            state["stage_idx"] += 1
        state["calls"] += 1
        if all_static or seq in static_set:
            return _STATIC_PNG
        return _MOVING_PNGS[state["stage_idx"] % len(_MOVING_PNGS)]

    phone.screencap_bytes = screencap_bytes
    return state


def _attach_mid_watch_drift(screen: Any, watch: bench.WatchEvidence, app: str) -> None:
    """Mutate player caption after the first capture of each watch to test 3-point drift detection."""
    orig_elements = screen.elements

    def drifted_elements(*, force_ocr: bool = False) -> list[Element]:
        els = orig_elements(force_ocr=force_ocr)
        obs = watch.proof_observer
        if not obs or not getattr(obs, "_observing", False):
            return els
        seq = int(obs._watch_seq)
        # Mutate caption on middle/end reads while keeping player surface valid.
        if not hasattr(screen, "_drift_reads"):
            screen._drift_reads = {}
        count = screen._drift_reads.get(seq, 0) + 1
        screen._drift_reads[seq] = count
        if count <= 1:
            return els
        out: list[Element] = []
        for el in els:
            if (
                (app == "instagram" and el.resource_id.endswith(":id/clips_caption_text"))
                or (app == "tiktok" and el.resource_id.endswith(":id/desc"))
                or (app == "youtube" and el.text and not el.text.startswith("@") and "hololive" in el.text.lower())
            ):
                out.append(
                    Element(
                        text=f"Drifted unrelated clip {seq}-{count} #hololive",
                        desc=el.desc,
                        resource_id=el.resource_id,
                        bounds=el.bounds,
                        enabled=el.enabled,
                        clickable=el.clickable,
                        selected=el.selected,
                        checked=el.checked,
                    )
                )
            else:
                out.append(el)
        return out

    screen.elements = drifted_elements


def _build_custom_session(
    app: str,
    tmp_path: Path,
    *,
    mode: str,
) -> _BuiltSession:
    """Build an actual long-session worker with off-niche or missing-identity player items."""
    assert mode in {"off_niche", "missing_identity"}
    clock = SimClock(start=0.0)
    deadline = _BASE_WALL + timedelta(seconds=1800)

    if app == "instagram":
        if mode == "off_niche":
            # Off-niche creator + off-niche caption on player surface.
            reels = [
                _reel_frame("chef_pasta_daily", f"Homemade pasta recipe {i} #cooking #food")
                for i in range(1, _ITEMS + 1)
            ]
        else:
            reels = [
                _reel_frame(ROBOCO, "", author_label="")
                for _ in range(_ITEMS)
            ]
        screen = _LongSessionIgScreen(clock, account_rows=[ROBOCO], creator_reels={ROBOCO: reels})
        driver, events = _make_ig_driver(
            screen,
            clock,
            tmp_path=tmp_path,
            watch_time_s=900,
            day_index=1,
            must_finish_by=deadline,
            nsf2_long_session=True,
        )
        worker = InstagramWarmup(driver)
    elif app == "tiktok":
        if mode == "off_niche":
            videos = [
                {
                    "creator": "Daily Chef",
                    "caption": f"Homemade pasta recipe {i} #cooking #food",
                    "post_time": f"{i} hours ago",
                    "music": f"Original sound - kitchen {i}",
                    "kind": "video",
                }
                for i in range(1, _ITEMS + 1)
            ]
        else:
            videos = [
                {
                    "creator": "",
                    "caption": "",
                    "post_time": f"{i} hours ago",
                    "music": "",
                    "kind": "video",
                }
                for i in range(1, _ITEMS + 1)
            ]
        screen = _TikTokLongSessionScreen(clock, videos=videos, page_size=3, player_continuation=True)
        driver, _phone, events, _ledger = _make_tt_driver(
            screen,
            clock,
            tmp_path=tmp_path,
            watch_time_s=900,
            must_finish_by=deadline,
            long_session=True,
            niche_searches=None,
        )
        worker = TikTokWarmup(driver)
    elif app == "youtube":
        if mode == "off_niche":
            clips = [
                {
                    "creator": "@chef_pasta_daily",
                    "caption": f"Homemade pasta recipe {i} #cooking #food",
                }
                for i in range(1, _ITEMS + 1)
            ]
        else:
            clips = [
                {
                    "creator": "",
                    "caption": "",
                }
                for _ in range(_ITEMS)
            ]
        screen = _YouTubeLongSessionScreen(chains={"Tile P0-0": clips})
        driver, events = _make_yt_driver(
            screen,
            clock,
            tmp_path=tmp_path,
            watch_time_s=900,
            must_finish_by=deadline,
            nsf2_long_session=True,
        )
        worker = YouTubeWarmup(driver)
    else:
        raise AssertionError(app)
    return _BuiltSession(app, worker, driver, events, clock, screen)


def _run_and_score(
    built: _BuiltSession,
    tmp_path: Path,
    *,
    static_watches: set[int] | None = None,
    all_static: bool = False,
    mid_watch_drift: bool = False,
) -> tuple[bool, bench.CaseResult, dict[str, Any], bench.WatchEvidence, dict[str, int]]:
    built.driver.phone.current = int(built.driver.spec.user)
    watch = bench.WatchEvidence(
        built.worker,
        require_playback_proof=True,
        evidence_dir=tmp_path / "evidence",
    )
    frame_state = _attach_in_memory_frames(
        built.driver.phone,
        watch,
        static_watches=static_watches,
        all_static=all_static,
    )
    if mid_watch_drift:
        _attach_mid_watch_drift(built.screen, watch, built.app)

    seeded = built.worker._run_seed_phase()
    result = bench.CaseResult(f"e2e_{built.app}", built.app, "seed")
    watch.score(result)
    metrics = result.checkpoints["nsf2_metrics"]
    return seeded, result, metrics, watch, frame_state


@pytest.mark.parametrize("app", ["instagram", "tiktok", "youtube"])
def test_nsf2_e2e_positive_one_search_two_missed_motion_proofs_reaches_ten_credited(
    app: str,
    tmp_path: Path,
) -> None:
    """One search with 14 items and 2 static-frame misses must continue to 10 unique credited watches."""
    built = _build_session(app, tmp_path, must_finish_by=_BASE_WALL + timedelta(seconds=1800))
    seeded, result, metrics, watch, frame_state = _run_and_score(
        built,
        tmp_path,
        static_watches={1, 2},
    )

    proof_rows = [row for row in watch.playback_evidence if row.get("t") == "playback_proof"]
    static_rejects = [row for row in proof_rows if row.get("reason") == "static_frames"]
    verified_rows = [row for row in proof_rows if row.get("verified") is True]

    assert seeded is True, f"{app}: _run_seed_phase returned False"
    assert built.driver.searches == 1, f"{app}: expected 1 driver search, got {built.driver.searches}"
    assert len(_ledger_entries(built.driver)) == 1, f"{app}: expected 1 ledger entry"
    assert built.driver.writes == 0, f"{app}: expected 0 writes"
    assert metrics["searches"] == 1, f"{app}: strict scorer saw {metrics['searches']} searches"
    assert len(static_rejects) == 2, f"{app}: expected 2 static-frame rejections, got {len(static_rejects)}"
    assert len(verified_rows) >= 10, f"{app}: expected >=10 motion-verified watches, got {len(verified_rows)}"
    assert all(row["frames_captured"] == 3 for row in proof_rows), f"{app}: expected 3-point captures"
    assert frame_state["calls"] >= 36, f"{app}: expected >=36 screencap_bytes calls (12*3), got {frame_state['calls']}"
    assert metrics["niche_watches"] == 10, (
        f"{app}: expected 10 strict unique credited watches after 2 static misses, "
        f"got {metrics['niche_watches']} (proof_rows={len(proof_rows)}, "
        f"reasons={[r.get('reason') for r in proof_rows]}, "
        f"verified_seeds={result.verified_seeds}, metrics={metrics})"
    )
    assert result.verified_seeds == 10, f"{app}: expected verified_seeds=10, got {result.verified_seeds}"
    assert metrics["niche_watches_per_search"] == 10.0
    assert result.passed is True
    assert metrics["all_watch_s"] > 0.0
    assert metrics["niche_watch_s"] > 0.0
    assert 0.0 < metrics["niche_watch_share"] <= 1.0


@pytest.mark.parametrize("app", ["instagram", "tiktok", "youtube"])
def test_nsf2_e2e_positive_clean_motion_meets_ninety_percent_share_threshold(
    app: str,
    tmp_path: Path,
) -> None:
    """Clean moving frames on one search must reach 10 unique credited watches at >=90% share."""
    built = _build_session(app, tmp_path, must_finish_by=_BASE_WALL + timedelta(seconds=1800))
    seeded, result, metrics, watch, _ = _run_and_score(built, tmp_path)

    proof_rows = [row for row in watch.playback_evidence if row.get("t") == "playback_proof"]
    assert seeded is True
    assert result.passed is True
    assert metrics["searches"] == 1
    assert metrics["niche_watches"] == 10
    assert metrics["niche_watches_per_search"] == 10.0
    assert metrics["niche_watch_share"] >= 0.9
    assert metrics["niche_watch_share_ge_90"] is True
    assert len(proof_rows) == 10
    assert all(row["verified"] is True and row["frames_captured"] == 3 for row in proof_rows)


@pytest.mark.parametrize("app", ["instagram", "tiktok", "youtube"])
def test_nsf2_e2e_negative_no_motion_never_credited(
    app: str,
    tmp_path: Path,
) -> None:
    """Static frames across the entire session must yield zero credited watches."""
    built = _build_session(app, tmp_path, watch_time_s=900, must_finish_by=_BASE_WALL + timedelta(seconds=1800))
    _seeded, result, metrics, watch, _ = _run_and_score(built, tmp_path, all_static=True)

    proof_rows = [row for row in watch.playback_evidence if row.get("t") == "playback_proof"]
    assert metrics["searches"] == 1
    assert metrics["niche_watches"] == 0
    assert result.verified_seeds == 0
    assert result.passed is False
    assert proof_rows and all(row["verified"] is False and row["reason"] == "static_frames" for row in proof_rows)
    assert built.driver.writes == 0


@pytest.mark.parametrize("app", ["instagram", "tiktok", "youtube"])
def test_nsf2_e2e_negative_off_niche_never_credited(
    app: str,
    tmp_path: Path,
) -> None:
    """Off-niche items with real motion must never receive niche watch credit."""
    assert not creators.is_niche("chef_pasta_daily Homemade pasta recipe 1 #cooking #food", "vtubers")
    built = _build_custom_session(app, tmp_path, mode="off_niche")
    _seeded, result, metrics, _watch, _ = _run_and_score(built, tmp_path)

    assert metrics["searches"] == 1
    assert metrics["niche_watches"] == 0
    assert result.verified_seeds == 0
    assert result.passed is False
    assert built.driver.writes == 0


@pytest.mark.parametrize("app", ["instagram", "tiktok", "youtube"])
def test_nsf2_e2e_negative_missing_identity_never_credited(
    app: str,
    tmp_path: Path,
) -> None:
    """Player screens without readable author/caption identity must never receive credit."""
    built = _build_custom_session(app, tmp_path, mode="missing_identity")
    _seeded, result, metrics, _watch, _ = _run_and_score(built, tmp_path)

    assert metrics["searches"] == 1
    assert metrics["niche_watches"] == 0
    assert result.verified_seeds == 0
    assert result.passed is False
    assert built.driver.writes == 0


@pytest.mark.parametrize("app", ["instagram", "tiktok", "youtube"])
def test_nsf2_e2e_negative_mid_watch_identity_drift_never_credited(
    app: str,
    tmp_path: Path,
) -> None:
    """Moving frames whose player identity drifts mid-watch must never receive credit."""
    built = _build_session(app, tmp_path, watch_time_s=900, must_finish_by=_BASE_WALL + timedelta(seconds=1800))
    _seeded, result, metrics, watch, _ = _run_and_score(built, tmp_path, mid_watch_drift=True)

    proof_rows = [row for row in watch.playback_evidence if row.get("t") == "playback_proof"]
    assert metrics["searches"] == 1
    assert metrics["niche_watches"] == 0
    assert result.verified_seeds == 0
    assert result.passed is False
    assert proof_rows and all(row["verified"] is False and row["reason"] == "identity_changed" for row in proof_rows)
    assert built.driver.writes == 0
