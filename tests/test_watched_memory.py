"""Tests for Step 2: per-brand 5-day watched-video memory."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from robotapp.warmup.watched_memory import WatchedVideoMemory, extract_card_creator_and_title
from robotapp.window import WIB

VTUBERS = "a3fbbea9b9fb493bb1473577aa94ad95"
SPEED = "a271b3cbb90546c8af2c937323f58977"
T0 = datetime(2026, 12, 16, 1, 0, tzinfo=WIB)


def test_watched_video_blocked_for_5_days_and_expires_after(tmp_path: Path) -> None:
    mem = WatchedVideoMemory(tmp_path / "watched_videos.json")
    mem.record_watched(
        VTUBERS,
        "youtube",
        creator="@TakoponClips",
        title="Hololive EN Funny Moments Compilation",
        now=T0,
    )

    assert mem.has_watched(
        VTUBERS,
        "youtube",
        creator="@TakoponClips",
        title="Hololive EN Funny Moments Compilation",
        now=T0 + timedelta(days=4, hours=23),
    )
    # After 5 full days, re-watching is allowed again.
    assert not mem.has_watched(
        VTUBERS,
        "youtube",
        creator="@TakoponClips",
        title="Hololive EN Funny Moments Compilation",
        now=T0 + timedelta(days=5, seconds=1),
    )


def test_watched_memory_matches_youtube_card_label_and_ig_tile_and_isolates_brands(tmp_path: Path) -> None:
    mem = WatchedVideoMemory(tmp_path / "watched_videos.json")
    mem.record_watched(
        VTUBERS,
        "youtube",
        creator="@takoponclips",
        title="Biboo loses it in Elden Ring",
        now=T0,
    )
    yt_card = (
        "Biboo loses it in Elden Ring - 14 minutes, 22 seconds - Go to channel - "
        "Takopon Clips - 210K views - 2 years ago - play video"
    )
    assert mem.has_watched(VTUBERS, "youtube", card_label=yt_card, now=T0 + timedelta(hours=2))
    # Different brand or different platform does not collide.
    assert not mem.has_watched(SPEED, "youtube", card_label=yt_card, now=T0 + timedelta(hours=2))
    assert not mem.has_watched(VTUBERS, "tiktok", card_label=yt_card, now=T0 + timedelta(hours=2))

    # Instagram tile format ("Reel by <handle>. <caption>")
    mem.record_watched(
        VTUBERS,
        "instagram",
        creator="kureijiollie",
        title="Hololive ID karaoke practice clip",
        now=T0,
    )
    assert mem.has_watched(
        VTUBERS,
        "instagram",
        card_label="Reel by kureijiollie. Hololive ID karaoke practice clip",
        now=T0 + timedelta(days=1),
    )


def test_explicit_video_id_and_filter_unwatched_and_blank_safety(tmp_path: Path) -> None:
    mem = WatchedVideoMemory(tmp_path / "watched_videos.json")
    mem.record_watched(VTUBERS, "tiktok", video_id="tt-vid-999", creator="@hololive_en", title="Advent debut", now=T0)

    assert mem.has_watched(VTUBERS, "tiktok", video_id="tt-vid-999", now=T0 + timedelta(days=2))
    # Blank frames are never falsely marked watched.
    assert not mem.has_watched(VTUBERS, "tiktok", creator="", title="", card_label="", now=T0)

    cards = [
        ("tt-vid-999", "Advent debut"),
        ("tt-vid-1000", "Justice karaoke clip"),
    ]
    unwatched = mem.filter_unwatched(
        VTUBERS,
        "tiktok",
        cards,
        label_fn=lambda c: c[1],
        id_fn=lambda c: c[0],
        now=T0 + timedelta(days=1),
    )
    assert unwatched == [("tt-vid-1000", "Justice karaoke clip")]


def test_extract_card_creator_and_title_parses_youtube_and_ig_labels() -> None:
    creator, title = extract_card_creator_and_title(
        "Mori Calliope Best Karaoke - 8 minutes, 10 seconds - Go to channel - MoriCalliope - 95K views - 1 year ago - play video"
    )
    assert creator == "moricalliope"
    assert title == "mori calliope best karaoke"

    ig_creator, ig_title = extract_card_creator_and_title("Reel by kobokanaeru. Singing stream highlight")
    assert ig_creator == "kobokanaeru"
    assert ig_title == "singing stream highlight"

    live_creator, live_title = extract_card_creator_and_title(
        "Cecilia's Slip of the Tongue Caught Everyone Off Guard - 2 minutes, 1 second - "
        "Go to channel Takopon Clips - Takopon Clips - 103 thousand views - 12 hours ago - play video"
    )
    assert live_creator == "takopon clips"
    assert live_title == "cecilia's slip of the tongue caught everyone off guard"
