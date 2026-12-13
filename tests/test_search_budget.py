from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from robotapp.warmup.search_budget import (
    MAX_LIVE_SEARCHES_PER_DAY,
    MIN_SEARCH_GAP_S,
    WIB,
    can_live_search,
    default_ledger_path,
    normalize_app,
    record_live_search,
    summary,
)
from robotapp.warmup.seed_steer import reserve_live_search


def test_normalize_app_aliases() -> None:
    assert normalize_app("ig") == "instagram"
    assert normalize_app("Instagram") == "instagram"
    assert normalize_app("tt") == "tiktok"
    assert normalize_app("TikTok") == "tiktok"
    assert normalize_app("yt") == "youtube"
    assert normalize_app("YOUTUBE") == "youtube"
    with pytest.raises(ValueError):
        normalize_app("threads")


def test_default_ledger_path() -> None:
    p = default_ledger_path(Path("C:/tmp/data"))
    assert p == Path("C:/tmp/data/sst-tmp/live_search_ledger.json")


def test_20_min_cooldown_and_per_app_independence(tmp_path: Path) -> None:
    ledger = tmp_path / "live_search_ledger.json"
    t0 = datetime(2026, 12, 13, 18, 0, 0, tzinfo=WIB)

    ok, reason = can_live_search("tt", ledger_path=ledger, now=t0)
    assert ok and "0/6 today" in reason

    record_live_search("tt", "hololive", mode="build_probe", ok=True, ledger_path=ledger, now=t0)

    # Blocked within 20 min for TikTok, even with failed previous search
    ok_soon, reason_soon = can_live_search("tiktok", ledger_path=ledger, now=t0 + timedelta(seconds=1199))
    assert not ok_soon
    assert "cooldown: wait 1s" in reason_soon

    # Allowed at exact 20m boundary
    ok_ready, reason_ready = can_live_search("tt", ledger_path=ledger, now=t0 + timedelta(seconds=MIN_SEARCH_GAP_S))
    assert ok_ready and "1/6 today" in reason_ready

    # Independent apps are not blocked by TikTok cooldown
    ok_yt, reason_yt = can_live_search("yt", ledger_path=ledger, now=t0 + timedelta(seconds=10))
    ok_ig, reason_ig = can_live_search("ig", ledger_path=ledger, now=t0 + timedelta(seconds=10))
    assert ok_yt and "0/6 today" in reason_yt
    assert ok_ig and "0/6 today" in reason_ig


def test_daily_cap_and_wib_midnight_rollover(tmp_path: Path) -> None:
    ledger = tmp_path / "live_search_ledger.json"
    base = datetime(2026, 12, 13, 1, 0, 0, tzinfo=WIB)
    for i in range(MAX_LIVE_SEARCHES_PER_DAY):
        t = base + timedelta(minutes=25 * i)
        allowed, _ = can_live_search("yt", ledger_path=ledger, now=t)
        assert allowed
        record_live_search("yt", f"q{i}", mode="live_warmup", ok=(i % 2 == 0), ledger_path=ledger, now=t)

    # Same WIB day, hours later (> 20 min gap), still blocked by daily cap 6/6
    later_same_day = datetime(2026, 12, 13, 23, 55, 0, tzinfo=WIB)
    blocked, reason = can_live_search("youtube", ledger_path=ledger, now=later_same_day)
    assert not blocked
    assert "daily cap 6/6 reached" in reason

    # Convert UTC time corresponding to 2026-12-13 23:55 WIB vs 2026-12-14 00:15 WIB (still gap < 20m from 23:55? last write was 03:05 WIB)
    next_wib_day_utc = datetime(2026, 12, 13, 17, 0, 1, tzinfo=timezone.utc)  # 2026-12-14 00:00:01+07:00
    allowed_next, reason_next = can_live_search("yt", ledger_path=ledger, now=next_wib_day_utc)
    assert allowed_next and "0/6 today" in reason_next

    rep = summary(ledger, now=later_same_day)
    assert rep["youtube"]["today_count"] == MAX_LIVE_SEARCHES_PER_DAY
    assert rep["youtube"]["allowed"] is False
    assert rep["tiktok"]["today_count"] == 0
    assert rep["tiktok"]["allowed"] is True


def test_reservation_counts_before_ui_and_fails_closed(tmp_path: Path) -> None:
    ledger = tmp_path / "live_search_ledger.json"
    phone = object()
    assert reserve_live_search(phone, "tt", "hololive", ledger_path=ledger)[0]
    assert not reserve_live_search(phone, "tt", "retry", ledger_path=ledger)[0]
    assert summary(ledger)["tiktok"]["today_count"] == 1

    ledger.write_text("{broken", encoding="utf-8")
    assert reserve_live_search(phone, "ig", "hololive", ledger_path=ledger) == (
        False, "search ledger unavailable",
    )
