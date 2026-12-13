"""Read-only BUILD MODE UI discovery probe for TikTok, YouTube, and Instagram search/profile screens (User 11 / vtubers)."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import timezone
from ..adb import ABORT_TEMP_C, MAX_TEMP_C, AdbPhone
from ..cli import _cleanup_space, _wake_screen, emit, ensure_vpn, enter_space, resolve_transports, screen_for
from ..config import Settings
from ..errors import NeedsHuman, NonRecoverableStop
from ..post.instagram import INSTAGRAM, InstagramPoster
from ..post.tiktok import PLAY_PACKAGE, TIKTOK_US, TikTokPoster, _dismiss_control, _says_play_sheet
from ..post.youtube import YOUTUBE, YouTubePoster
from ..recovery import detect_non_recoverable
from ..secrets import Chameleon
from ..spaces import restore_stock_ime
from ..ui import Element, ScreenTimeout, find, find_exact
from ..window import WIB, LockHeld, PhoneLock, build_mode, now_wib
from .base import filter_app_elements
from .search_budget import can_live_search, default_ledger_path, record_live_search

log = logging.getLogger("robotapp")

VTUBERS_BRAND_ID = "a3fbbea9b9fb493bb1473577aa94ad95"
VTUBERS_USER = 11
VTUBERS_PROXY_ID = "dbe4201d-8721-48e2-8488-e1c09ab59f3a"


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (s or "").lower()).strip("_") or "item"


def _clean_bidi(s: str) -> str:
    return "".join(ch for ch in (s or "") if unicodedata.category(ch) != "Cf").strip()


def _is_fatal_probe_exc(exc: Exception) -> bool:
    if isinstance(exc, (NeedsHuman, NonRecoverableStop)):
        return True
    if isinstance(exc, RuntimeError) and str(exc).startswith(("thermal_", "battery_low")):
        return True
    return False


def _summarize_elements(els: list[Element], limit: int = 80) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for e in filter_app_elements(els):
        if not (e.text or e.desc or e.clickable):
            continue
        out.append(
            {
                "text": (e.text or "")[:120],
                "desc": (e.desc or "")[:120],
                "id": e.resource_id.split("/")[-1] if "/" in e.resource_id else e.resource_id,
                "full_id": e.resource_id,
                "bounds": list(e.bounds),
                "clickable": e.clickable,
                "selected": e.selected,
            }
        )
        if len(out) >= limit:
            break
    return out


def _dump(screen, out_dir: Path, name: str, summary: dict[str, Any]) -> list[Element]:
    els = screen.elements()
    xml = screen.dump_xml() or ""
    out_dir.mkdir(parents=True, exist_ok=True)
    xml_path = out_dir / f"{name}.xml"
    xml_path.write_text(xml, encoding="utf-8")
    summary["dumps"][name] = {
        "xml": str(xml_path),
        "bytes": len(xml.encode("utf-8")),
        "elements": _summarize_elements(els),
    }
    print(f"[dump] {name}.xml ({len(els)} els, {len(xml)} chars)", flush=True)
    return els


def _check_safe(phone: AdbPhone, els: list[Element], platform: str) -> None:
    bat = phone.battery()
    if bat.temperature_c >= MAX_TEMP_C:
        raise RuntimeError(f"thermal_pause: {bat.temperature_c:.1f} C >= {MAX_TEMP_C}")
    if bat.temperature_c >= ABORT_TEMP_C:
        raise RuntimeError(f"thermal_abort: {bat.temperature_c:.1f} C")
    if bat.level < 25:
        raise RuntimeError(f"battery_low: {bat.level}%")
    found = detect_non_recoverable(phone, els, platform, min_battery=25)
    if found is not None:
        scope, kind, why = found
        raise NonRecoverableStop(why, scope=scope, kind=kind)


def _submit_ime(phone: AdbPhone, screen) -> None:
    w, h = screen.size()
    try:
        screen.tap_xy(int(w * 0.91), int(h * 0.925))
    except Exception:
        phone.shell("input keyevent 66", timeout=15)


def _find_search_input(els: list[Element], width: int, height: int) -> Element | None:
    app = filter_app_elements(els)
    by_id = next(
        (
            e
            for e in app
            if e.enabled
            and e.bounds[1] < height * 0.25
            and (
                e.resource_id.endswith(
                    (":id/i2t", ":id/i3_", ":id/search_edit_text", ":id/action_bar_search_edit_text", ":id/search_src_text")
                )
                or "search" in e.resource_id.lower()
            )
            and e.bounds[2] >= width * 0.40
        ),
        None,
    )
    if by_id is not None:
        return by_id
    return next(
        (
            e
            for e in app
            if e.enabled
            and e.clickable
            and e.bounds[1] < height * 0.22
            and e.bounds[0] <= width * 0.45
            and e.bounds[2] >= width * 0.45
            and not any(bad in f"{e.text} {e.desc}".lower() for bad in ("back", "navigate up", "clear"))
        ),
        None,
    )


def _tap_clear_if_present(screen, els: list[Element], width: int, height: int) -> None:
    clr = next(
        (
            e
            for e in filter_app_elements(els)
            if e.enabled
            and e.clickable
            and e.bounds[1] < height * 0.25
            and e.bounds[0] >= width * 0.60
            and any(k in f"{e.text} {e.desc}".lower() for k in ("clear", "delete"))
        ),
        None,
    )
    if clr is not None:
        screen.tap(clr)
        time.sleep(0.5)


def _wait_phone_lock(lock: PhoneLock, max_wait_s: float = 720.0) -> None:
    deadline = time.monotonic() + max_wait_s
    while True:
        try:
            info = lock.acquire(wait_s=0.0)
            print(f"[lock] acquired pid={info.pid} until={info.until}", flush=True)
            return
        except LockHeld as exc:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"PhoneLock still held after {max_wait_s:.0f}s: {exc}") from exc
            print(f"[lock] waiting 20s ({exc})", flush=True)
            time.sleep(20.0)


def _dismiss_tt_play(phone: AdbPhone, screen) -> None:
    for _ in range(2):
        els = screen.elements()
        if _says_play_sheet(els) or phone.fore_app()[0] == PLAY_PACKAGE:
            btn = _dismiss_control(els)
            if btn is not None:
                screen.tap(btn)
            else:
                screen.press_back()
            time.sleep(1.2)
            continue
        break


def _probe_tiktok(
    phone: AdbPhone,
    screen,
    out_dir: Path,
    report: dict[str, Any],
    *,
    queries: tuple[str, ...] = ("vtuber clips",),
    ledger_path: Path,
) -> None:
    tt_rep: dict[str, Any] = {"status": "ok", "profiles": {}, "users_seen": {}, "errors": {}, "search_btn_found": False, "dumps": {}}
    report["tiktok"] = tt_rep
    poster = TikTokPoster(phone, screen, None, "sst-probe-tt", package=TIKTOK_US, user=VTUBERS_USER, emit=emit)  # type: ignore[arg-type]
    try:
        poster._open()
        _dismiss_tt_play(phone, screen)
        els = screen.elements()
        _check_safe(phone, els, "tiktok")
        try:
            poster._tap_nav("Profile")
            time.sleep(2.0)
            p_els = _dump(screen, out_dir, "tt_profile_own", tt_rep)
            handle = next((_clean_bidi(e.text) for e in p_els if (e.text or "").strip().startswith("@")), None)
            tt_rep["own_handle"] = handle
        except Exception as exc:
            if _is_fatal_probe_exc(exc):
                raise
            tt_rep["own_handle_err"] = str(exc)
        for _ in range(4):
            cur = filter_app_elements(screen.elements())
            if any(e.says("For You") for e in cur) and not any(e.says("Edit profile") for e in cur):
                break
            if not poster._tap_nav("Home"):
                screen.press_back()
            time.sleep(1.5)
        _dismiss_tt_play(phone, screen)
        fy_els = _dump(screen, out_dir, "tt_foryou", tt_rep)
        _check_safe(phone, fy_els, "tiktok")

        w, h = screen.size()
        app_els = filter_app_elements(fy_els)
        search_btn = next(
            (
                e
                for e in app_els
                if e.enabled
                and e.bounds[1] < h * 0.25
                and e.bounds[0] >= w * 0.70
                and (e.resource_id.endswith((":id/kf7", ":id/vpr")) or e.says("Search") or "search" in (e.desc or "").lower())
            ),
            None,
        ) or next(
            (e for e in app_els if e.enabled and e.clickable and e.bounds[1] < h * 0.25 and "search" in f"{e.text} {e.desc}".lower()),
            None,
        )
        tt_rep["search_btn_found"] = search_btn is not None
        if search_btn is None:
            tt_rep["status"] = "search_btn_missing"
            return
        screen.tap(search_btn)
        time.sleep(1.8)
        _dismiss_tt_play(phone, screen)
        _dump(screen, out_dir, "tt_search_input", tt_rep)

        prev_query = ""
        for idx, query in enumerate(queries):
            allowed, reason = can_live_search("tiktok", ledger_path=ledger_path)
            if not allowed:
                print(f"[budget] skip tiktok search {query!r}: {reason}", flush=True)
                tt_rep.setdefault("budget_skipped", []).append({"query": query, "reason": reason})
                continue
            try:
                cur = filter_app_elements(screen.elements())
                clear_btn = next(
                    (
                        e
                        for e in cur
                        if e.enabled
                        and e.bounds[1] < h * 0.25
                        and (e.resource_id.endswith(":id/d39") or "clear search" in (e.desc or "").lower())
                    ),
                    None,
                )
                if clear_btn is not None:
                    screen.tap(clear_btn)
                    time.sleep(1.0)
                    cur = filter_app_elements(screen.elements())
                box = _find_search_input(cur, w, h)
                if box is None and idx > 0:
                    screen.press_back()
                    time.sleep(1.2)
                    cur = filter_app_elements(screen.elements())
                    box = _find_search_input(cur, w, h)
                if box is not None:
                    screen.tap(box)
                    time.sleep(0.6)
                    cur = filter_app_elements(screen.elements())
                    box_now = _find_search_input(cur, w, h)
                    txt_now = _clean_bidi(box_now.text) if box_now is not None else ""
                    # Only clear if text equals previous query (avoid clearing empty-field trending hints)
                    if txt_now and prev_query and txt_now.lower() == prev_query.lower():
                        clear2 = next(
                            (
                                e
                                for e in cur
                                if e.enabled
                                and e.bounds[1] < h * 0.25
                                and (e.resource_id.endswith(":id/d39") or "clear search" in (e.desc or "").lower())
                            ),
                            None,
                        )
                        if clear2 is not None:
                            screen.tap(clear2)
                            time.sleep(0.8)
                        else:
                            screen.clear_field()
                            time.sleep(0.4)
                screen.type_text(query, index=0)
                prev_query = query
                time.sleep(0.8)
                sub_els = filter_app_elements(screen.elements())
                submit_btn = next(
                    (
                        e
                        for e in sub_els
                        if e.enabled
                        and e.clickable
                        and e.bounds[0] >= w * 0.70
                        and e.bounds[1] < h * 0.22
                        and (e.says("Search") or e.resource_id.endswith(":id/tv_search_textview"))
                    ),
                    None,
                )
                if submit_btn is not None:
                    screen.tap(submit_btn)
                else:
                    _submit_ime(phone, screen)
                time.sleep(2.5)
                record_live_search("tiktok", query, mode="build_probe", ok=True, ledger_path=ledger_path)
                _dismiss_tt_play(phone, screen)
                slug = _slug(query)
                res_els = _dump(screen, out_dir, f"tt_results_top_{slug}", tt_rep)

                users_tab = find_exact(filter_app_elements(res_els), "Users")
                if users_tab is not None:
                    screen.tap(users_tab)
                    time.sleep(2.2)
                    u_els = _dump(screen, out_dir, f"tt_results_users_{slug}", tt_rep)
                    u_app = filter_app_elements(u_els)
                    users_seen = [
                        _clean_bidi(e.text)
                        for e in u_app
                        if e.resource_id.endswith(":id/tv_username") and _clean_bidi(e.text)
                    ]
                    tt_rep["users_seen"][slug] = users_seen

                    pick_limit = 2 if query == "vtuber clips" else 1
                    rows = [
                        e
                        for e in u_app
                        if e.enabled
                        and e.clickable
                        and h * 0.16 < e.bounds[1] < h * 0.85
                        and e.area >= (w * h) * 0.03
                        and not e.says("Follow")
                        and not e.resource_id.endswith(":id/ufr")
                    ]
                    seen_y: list[int] = []
                    picked = 0
                    for row in sorted(rows, key=lambda e: (e.bounds[1], e.bounds[0])):
                        if any(abs(row.bounds[1] - sy) < 90 for sy in seen_y):
                            continue
                        seen_y.append(row.bounds[1])
                        # Tap left/middle username region (x < 0.70 * w) so we never hit Follow on the right
                        tap_x = min(int(w * 0.40), row.bounds[0] + max(40, int((row.bounds[2] - row.bounds[0]) * 0.35)))
                        tap_y = (row.bounds[1] + row.bounds[3]) // 2
                        screen.tap_xy(tap_x, tap_y)
                        time.sleep(2.2)
                        cp_els = _dump(screen, out_dir, f"tt_creator_profile_{slug}_{picked + 1}", tt_rep)
                        _check_safe(phone, cp_els, "tiktok")
                        handles = [
                            _clean_bidi(e.text or e.desc)
                            for e in filter_app_elements(cp_els)
                            if _clean_bidi(e.text).startswith("@") or _clean_bidi(e.desc).startswith("@")
                        ]
                        tt_rep["profiles"][f"{slug}_{picked + 1}"] = handles
                        picked += 1
                        screen.press_back()
                        time.sleep(1.5)
                        if picked >= pick_limit:
                            break
                time.sleep(1.0)
            except Exception as exc:
                if _is_fatal_probe_exc(exc):
                    raise
                record_live_search("tiktok", query, mode="build_probe", ok=False, ledger_path=ledger_path)
                tt_rep["errors"][query] = str(exc)
    finally:
        try:
            phone.force_stop(TIKTOK_US, VTUBERS_USER)
        except Exception:
            pass


def _probe_youtube(
    phone: AdbPhone,
    screen,
    out_dir: Path,
    report: dict[str, Any],
    *,
    queries: tuple[str, ...] = ("hololive",),
    ledger_path: Path,
) -> None:
    yt_rep: dict[str, Any] = {"status": "ok", "channels": {}, "errors": {}, "dumps": {}}
    report["youtube"] = yt_rep
    poster = YouTubePoster(phone, screen, None, "sst-probe-yt", package=YOUTUBE, user=VTUBERS_USER, emit=emit)  # type: ignore[arg-type]
    try:
        poster._open()
        try:
            you_els = poster._open_you() or screen.elements()
            _dump(screen, out_dir, "yt_you", yt_rep)
            yt_rep["own_texts"] = [(e.text or e.desc) for e in filter_app_elements(you_els) if (e.text or e.desc)][:15]
        except Exception as exc:
            yt_rep["own_err"] = str(exc)
        poster._back_to_feed()
        time.sleep(1.5)
        h_els = _dump(screen, out_dir, "yt_home", yt_rep)
        _check_safe(phone, h_els, "youtube")

        w, h = screen.size()
        shorts_tab = next((e for e in filter_app_elements(h_els) if e.enabled and e.bounds[1] > h * 0.85 and e.says("Shorts")), None)
        if shorts_tab is not None:
            screen.tap(shorts_tab)
            time.sleep(2.2)
            shorts_wait_end = time.monotonic() + 8.0
            while time.monotonic() < shorts_wait_end:
                s_cur = filter_app_elements(screen.elements())
                if not any(
                    e.resource_id.endswith(":id/reel_playback_loading_spinner") or e.says("Please Wait")
                    for e in s_cur
                ):
                    break
                time.sleep(1.5)
            _dump(screen, out_dir, "yt_shorts", yt_rep)
            home_tab = next((e for e in filter_app_elements(screen.elements()) if e.enabled and e.bounds[1] > h * 0.85 and e.says("Home")), None)
            if home_tab is not None:
                screen.tap(home_tab)
            else:
                poster._back_to_feed()
            time.sleep(1.5)

        cur = filter_app_elements(screen.elements())
        sbtn = next((e for e in cur if e.enabled and e.bounds[1] < h * 0.25 and e.says("Search")), None)
        if sbtn is None:
            yt_rep["status"] = "search_btn_missing"
            return
        screen.tap(sbtn)
        time.sleep(1.5)
        _dump(screen, out_dir, "yt_search_input", yt_rep)

        for idx, query in enumerate(queries):
            allowed, reason = can_live_search("youtube", ledger_path=ledger_path)
            if not allowed:
                print(f"[budget] skip youtube search {query!r}: {reason}", flush=True)
                yt_rep.setdefault("budget_skipped", []).append({"query": query, "reason": reason})
                continue
            try:
                if idx > 0:
                    cur = filter_app_elements(screen.elements())
                    sbtn2 = _find_search_input(cur, w, h) or next(
                        (e for e in cur if e.enabled and e.bounds[1] < h * 0.25 and e.says("Search")),
                        None,
                    )
                    if sbtn2 is not None:
                        screen.tap(sbtn2)
                        time.sleep(0.8)
                        _tap_clear_if_present(screen, screen.elements(), w, h)
                try:
                    screen.clear_field()
                except Exception:
                    pass
                screen.type_text(query, index=0)
                time.sleep(0.5)
                _submit_ime(phone, screen)
                time.sleep(2.5)
                record_live_search("youtube", query, mode="build_probe", ok=True, ledger_path=ledger_path)
                slug = _slug(query)
                res_els = _dump(screen, out_dir, f"yt_results_{slug}", yt_rep)

                ch_chip = next((e for e in filter_app_elements(res_els) if e.enabled and e.bounds[1] < h * 0.35 and e.says("Channels")), None)
                filtered_channels = False
                ch_els = res_els
                if ch_chip is not None:
                    screen.tap(ch_chip)
                    time.sleep(2.0)
                    ch_els = _dump(screen, out_dir, f"yt_results_channels_{slug}", yt_rep)
                    filtered_channels = True
                else:
                    more_btn = next(
                        (e for e in filter_app_elements(res_els) if e.enabled and e.bounds[1] < h * 0.25 and e.says("More options")),
                        None,
                    )
                    if more_btn is not None:
                        screen.tap(more_btn)
                        time.sleep(1.0)
                        menu_els = _dump(screen, out_dir, f"yt_results_more_options_{slug}", yt_rep)
                        f_btn = next(
                            (e for e in filter_app_elements(menu_els) if e.enabled and (e.says("Search filters") or e.says("Filters"))),
                            None,
                        )
                        if f_btn is not None:
                            screen.tap(f_btn)
                            time.sleep(1.0)
                            sf_els = _dump(screen, out_dir, f"yt_search_filters_{slug}", yt_rep)
                            ch_opt = next((e for e in filter_app_elements(sf_els) if e.enabled and e.says("Channel")), None)
                            if ch_opt is None:
                                type_btn = (
                                    next((e for e in filter_app_elements(sf_els) if e.enabled and e.clickable and e.says("All")), None)
                                    or next((e for e in filter_app_elements(sf_els) if e.enabled and e.says("All")), None)
                                    or next((e for e in filter_app_elements(sf_els) if e.enabled and e.clickable and e.says("Type")), None)
                                    or next((e for e in filter_app_elements(sf_els) if e.enabled and e.says("Type")), None)
                                )
                                if type_btn is not None:
                                    screen.tap(type_btn)
                                    time.sleep(0.8)
                                    ch_opt = next((e for e in filter_app_elements(screen.elements()) if e.enabled and e.says("Channel")), None)
                            if ch_opt is not None:
                                screen.tap(ch_opt)
                                time.sleep(0.8)
                                ap_btn = next((e for e in filter_app_elements(screen.elements()) if e.enabled and e.says("Apply")), None)
                                if ap_btn is not None:
                                    screen.tap(ap_btn)
                                    time.sleep(2.0)
                                    ch_els = _dump(screen, out_dir, f"yt_results_channels_{slug}", yt_rep)
                                    filtered_channels = True
                        if not filtered_channels:
                            for _ in range(2):
                                cur_r = filter_app_elements(screen.elements())
                                if any(e.resource_id.endswith(":id/search_query") or (e.bounds[1] < h * 0.25 and e.says("More options")) for e in cur_r):
                                    break
                                screen.press_back()
                                time.sleep(0.8)

                pick_limit = 2 if query == "vtuber clips" else 1
                cands = []
                for e in filter_app_elements(ch_els):
                    if not (e.enabled and e.clickable and h * 0.16 <= e.bounds[1] <= h * 0.85):
                        continue
                    label = _clean_bidi(f"{e.text} {e.desc}")
                    if not label:
                        continue
                    low = label.lower()
                    if any(bad in low for bad in ("subscribe", "sponsored", "action menu", "search", "navigate up", "more options", "clear")):
                        continue
                    if low.startswith("go to channel "):
                        cands.append(e)
                    elif e.area >= (w * h) * 0.04 and (filtered_channels or ("- play video" not in low and not low.endswith("play video"))):
                        cands.append(e)
                seen_y: list[int] = []
                picked = 0
                for cand in sorted(cands, key=lambda e: (e.bounds[1], e.bounds[0])):
                    if any(abs(cand.bounds[1] - sy) < 90 for sy in seen_y):
                        continue
                    seen_y.append(cand.bounds[1])
                    suffix = f"{slug}_{picked + 1}" if pick_limit > 1 else slug
                    screen.tap(cand)
                    time.sleep(2.2)
                    cp_els = _dump(screen, out_dir, f"yt_channel_home_{suffix}", yt_rep)
                    _check_safe(phone, cp_els, "youtube")
                    handles = [
                        _clean_bidi(e.text or e.desc)
                        for e in filter_app_elements(cp_els)
                        if "@" in (e.text or "") or "@" in (e.desc or "")
                    ]
                    yt_rep["channels"][suffix] = handles[:5]

                    vtab = next((e for e in filter_app_elements(cp_els) if e.enabled and h * 0.08 <= e.bounds[1] <= h * 0.72 and e.says("Videos")), None)
                    if vtab is not None:
                        screen.tap(vtab)
                        time.sleep(2.0)
                        _dump(screen, out_dir, f"yt_channel_videos_{suffix}", yt_rep)

                    stab = next((e for e in filter_app_elements(screen.elements()) if e.enabled and h * 0.08 <= e.bounds[1] <= h * 0.72 and e.says("Shorts")), None)
                    if stab is not None:
                        screen.tap(stab)
                        time.sleep(2.0)
                        _dump(screen, out_dir, f"yt_channel_shorts_{suffix}", yt_rep)

                    picked += 1
                    for _ in range(3):
                        screen.press_back()
                        time.sleep(1.2)
                        cur2 = filter_app_elements(screen.elements())
                        if any(e.bounds[1] < h * 0.25 and (e.says("Search") or query.lower() in (e.text or "").lower()) for e in cur2):
                            break
                    if picked >= pick_limit:
                        break
                time.sleep(1.0)
            except Exception as exc:
                if _is_fatal_probe_exc(exc):
                    raise
                record_live_search("youtube", query, mode="build_probe", ok=False, ledger_path=ledger_path)
                yt_rep["errors"][query] = str(exc)
    finally:
        try:
            phone.force_stop(YOUTUBE, VTUBERS_USER)
        except Exception:
            pass


def _is_ig_blocked(phone: AdbPhone, els: list[Element]) -> str | None:
    fore = " ".join(str(x) for x in phone.fore_app()).lower()
    if "challengeactivity" in fore:
        return f"ChallengeActivity ({fore})"
    txt = " ".join(f"{e.text} {e.desc}".lower() for e in filter_app_elements(els))
    markers = (
        "confirm you're human",
        "confirm you are human",
        "we suspended your account",
        "enter the code",
        "log in",
        "create new account",
        "help us confirm",
        "verify your account",
        "check your notifications",
        "try another way",
    )
    for m in markers:
        if m in txt:
            return f"IG blocked marker {m!r}"
    return None


def _probe_instagram(
    phone: AdbPhone,
    screen,
    out_dir: Path,
    report: dict[str, Any],
    *,
    status_only: bool = True,
    queries: tuple[str, ...] = ("hololive",),
    ledger_path: Path,
) -> None:
    ig_rep: dict[str, Any] = {"status": "ok", "profiles": {}, "errors": {}, "dumps": {}}
    report["instagram"] = ig_rep
    try:
        phone.start_app(INSTAGRAM, VTUBERS_USER)
        time.sleep(5.0)
        els = screen.elements()
        blocked = _is_ig_blocked(phone, els)
        if blocked:
            _dump(screen, out_dir, "ig_blocked", ig_rep)
            ig_rep["status"] = "checkpoint"
            ig_rep["reason"] = blocked
            return
        try:
            _check_safe(phone, els, "instagram")
        except (NeedsHuman, NonRecoverableStop) as exc:
            _dump(screen, out_dir, "ig_blocked", ig_rep)
            ig_rep["status"] = "checkpoint"
            ig_rep["reason"] = str(exc)
            return

        poster = InstagramPoster(phone, screen, None, "sst-probe-ig", package=INSTAGRAM, user=VTUBERS_USER, emit=emit)  # type: ignore[arg-type]
        _dump(screen, out_dir, "ig_home", ig_rep)
        if poster._tap_nav("Profile"):
            time.sleep(2.0)
            p_els = _dump(screen, out_dir, "ig_profile_own", ig_rep)
            ig_rep["own_handle"] = next((e.text.strip() for e in filter_app_elements(p_els) if (e.text or "").startswith("@")), None)

        if poster._tap_nav("Reels"):
            time.sleep(2.5)
            _dump(screen, out_dir, "ig_reels", ig_rep)

        if status_only:
            ig_rep["status"] = "ok_status_only"
            return

        if not poster._tap_nav("Search and explore"):
            btn = find(filter_app_elements(screen.elements()), "Search and explore") or find(filter_app_elements(screen.elements()), "Search")
            if btn is not None:
                screen.tap(btn)
        time.sleep(2.0)
        ex_els = _dump(screen, out_dir, "ig_explore", ig_rep)
        w, h = screen.size()

        def _focus_ig_search() -> None:
            cur = filter_app_elements(screen.elements())
            box = _find_search_input(cur, w, h) or next(
                (e for e in cur if e.enabled and e.bounds[1] < h * 0.25 and "search" in f"{e.text} {e.desc}".lower()),
                None,
            )
            if box is not None:
                screen.tap(box)
                time.sleep(0.8)
                _tap_clear_if_present(screen, screen.elements(), w, h)

        _focus_ig_search()
        _dump(screen, out_dir, "ig_search_input", ig_rep)

        # Phrase test first (counted against live search budget)
        phrase_q = "vtuber clips funny moments"
        allowed_p, reason_p = can_live_search("instagram", ledger_path=ledger_path)
        if not allowed_p:
            print(f"[budget] skip instagram search {phrase_q!r}: {reason_p}", flush=True)
            ig_rep.setdefault("budget_skipped", []).append({"query": phrase_q, "reason": reason_p})
        else:
            screen.type_text(phrase_q, index=0)
            time.sleep(0.8)
            _submit_ime(phone, screen)
            time.sleep(2.5)
            record_live_search("instagram", phrase_q, mode="build_probe", ok=True, ledger_path=ledger_path)
            _dump(screen, out_dir, "ig_results_phrase", ig_rep)

        for query in queries:
            allowed_q, reason_q = can_live_search("instagram", ledger_path=ledger_path)
            if not allowed_q:
                print(f"[budget] skip instagram search {query!r}: {reason_q}", flush=True)
                ig_rep.setdefault("budget_skipped", []).append({"query": query, "reason": reason_q})
                continue
            try:
                time.sleep(6.0)
                _focus_ig_search()
                try:
                    screen.clear_field()
                except Exception:
                    pass
                screen.type_text(query, index=0)
                time.sleep(1.5)
                slug = _slug(query)
                _dump(screen, out_dir, f"ig_search_autocomplete_{slug}", ig_rep)
                _submit_ime(phone, screen)
                time.sleep(2.5)
                record_live_search("instagram", query, mode="build_probe", ok=True, ledger_path=ledger_path)
                top_els = _dump(screen, out_dir, f"ig_results_top_{slug}", ig_rep)
                blocked2 = _is_ig_blocked(phone, top_els)
                if blocked2:
                    _dump(screen, out_dir, "ig_blocked", ig_rep)
                    ig_rep["status"] = "checkpoint"
                    ig_rep["reason"] = blocked2
                    return

                acc_tab = next((e for e in filter_app_elements(top_els) if e.enabled and e.bounds[1] < h * 0.35 and e.says("Accounts")), None)
                if acc_tab is not None:
                    screen.tap(acc_tab)
                    time.sleep(2.0)
                    acc_els = _dump(screen, out_dir, f"ig_results_accounts_{slug}", ig_rep)
                    rows = [
                        e
                        for e in filter_app_elements(acc_els)
                        if e.enabled and e.clickable and h * 0.16 <= e.bounds[1] <= h * 0.85 and e.bounds[0] < w * 0.70 and e.area >= (w * h) * 0.02
                    ]
                    if rows:
                        screen.tap(sorted(rows, key=lambda e: e.bounds[1])[0])
                        time.sleep(2.2)
                        cp_els = _dump(screen, out_dir, f"ig_creator_profile_{slug}", ig_rep)
                        ig_rep["profiles"][slug] = [_clean_bidi(e.text or e.desc) for e in filter_app_elements(cp_els) if (e.text or e.desc)][:12]
                        reels_tab = next(
                            (
                                e
                                for e in filter_app_elements(cp_els)
                                if e.enabled
                                and h * 0.30 <= e.bounds[1] <= h * 0.80
                                and "reels" in f"{e.text} {e.desc}".lower()
                            ),
                            None,
                        )
                        if reels_tab is not None:
                            screen.tap(reels_tab)
                            time.sleep(2.0)
                            _dump(screen, out_dir, f"ig_creator_reels_{slug}", ig_rep)
                        screen.press_back()
                        time.sleep(1.5)
            except Exception as exc:
                if _is_fatal_probe_exc(exc):
                    raise
                record_live_search("instagram", query, mode="build_probe", ok=False, ledger_path=ledger_path)
                ig_rep["errors"][query] = str(exc)
    finally:
        try:
            phone.force_stop(INSTAGRAM, VTUBERS_USER)
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BUILD MODE UI discovery probe")
    parser.add_argument("--apps", default="tt,yt,ig", help="Comma-separated apps to probe: tt,yt,ig")
    parser.add_argument("--tt-queries", default="vtuber clips", help="Comma-separated TikTok search queries (default 1 query)")
    parser.add_argument("--yt-queries", default="hololive", help="Comma-separated YouTube search queries (default 1 query)")
    parser.add_argument(
        "--ig-status-only",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Only check IG checkpoint/handle with 0 searches (default True while paused on #11)",
    )
    parser.add_argument("--ig-queries", default="hololive", help="Comma-separated IG queries if --no-ig-status-only")
    args = parser.parse_args(argv)
    apps = {a.strip().lower() for a in args.apps.split(",") if a.strip()}
    tt_queries = tuple(q.strip() for q in args.tt_queries.split(",") if q.strip())
    yt_queries = tuple(q.strip() for q in args.yt_queries.split(",") if q.strip())
    ig_queries = tuple(q.strip() for q in args.ig_queries.split(",") if q.strip())

    if not build_mode():
        print("ERROR: ROBOTAPP_BUILD_MODE=1 required", flush=True)
        return 2
    now = now_wib()
    if 5 <= now.hour < 10 and (now.hour > 5 or now.minute >= 30):
        print(f"ERROR: posting hours {now:%H:%M} WIB; refusing probe", flush=True)
        return 3

    settings = Settings.load()
    out_dir = settings.data_dir / "sst-tmp" / "warmup_search"
    ledger_path = default_ledger_path(settings.data_dir)
    report_path = settings.data_dir / "sst-tmp" / "ui_probe_report_part2.json"
    report: dict[str, Any] = {"started_at": datetime.now(WIB).isoformat()}

    lock = PhoneLock(holder="robotapp", fallback=settings.data_dir / "phone.lock")
    _wait_phone_lock(lock, max_wait_s=720.0)
    phone = None
    screen = None
    try:
        from ..window import WindowGuard

        serial, pool = resolve_transports(settings, emit_event=False)
        phone = AdbPhone(
            settings.adb,
            serial,
            guard=WindowGuard(mode="warmup"),
            usb_serial=settings.usb_serial,
            configured_serial=settings.serial,
            transports=pool,
            transport_cache=settings.data_dir / "transports.json",
        )
        phone.sync_wifi_if_needed()
        bat = phone.battery()
        report["battery"] = {"level": bat.level, "temp_c": bat.temperature_c}
        print(f"[phone] serial={phone.serial} battery={bat.level}% temp={bat.temperature_c:.1f}C", flush=True)
        if bat.temperature_c >= 44.0 or bat.level < 26:
            raise RuntimeError(f"battery/heat guard: {bat.level}% / {bat.temperature_c:.1f}C")

        screen = screen_for(phone, settings, platform="tiktok")
        chameleon = Chameleon(settings.chameleon_url, settings.chameleon_token)
        timezone.to_us(phone, timezone.NEW_YORK)
        _wake_screen(phone)
        enter_space(phone, VTUBERS_USER)
        restore_stock_ime(phone, VTUBERS_USER)

        if not ensure_vpn(phone, screen, chameleon, settings, VTUBERS_USER, VTUBERS_PROXY_ID, emit):
            report["vpn_ok"] = False
            raise RuntimeError("space 11 VPN failed to wake/rebuild")
        report["vpn_ok"] = True
        try:
            screen.detach()
        except Exception:
            pass

        if "tt" in apps:
            try:
                _probe_tiktok(phone, screen, out_dir, report, queries=tt_queries, ledger_path=ledger_path)
            except Exception as exc:
                if _is_fatal_probe_exc(exc):
                    raise
                report.setdefault("tiktok", {})["error"] = str(exc)
        if "yt" in apps:
            try:
                _probe_youtube(phone, screen, out_dir, report, queries=yt_queries, ledger_path=ledger_path)
            except Exception as exc:
                if _is_fatal_probe_exc(exc):
                    raise
                report.setdefault("youtube", {})["error"] = str(exc)
        if "ig" in apps:
            try:
                _probe_instagram(
                    phone,
                    screen,
                    out_dir,
                    report,
                    status_only=bool(args.ig_status_only),
                    queries=ig_queries,
                    ledger_path=ledger_path,
                )
            except Exception as exc:
                if _is_fatal_probe_exc(exc):
                    raise
                report.setdefault("instagram", {})["error"] = str(exc)
        report["finished_at"] = datetime.now(WIB).isoformat()
    finally:
        if phone is not None:
            _cleanup_space(
                phone,
                screen=screen,
                restore_tz=True,
                stop_packages=(TIKTOK_US, YOUTUBE, INSTAGRAM),
                user=VTUBERS_USER,
            )
        lock.release()
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[done] report saved to {report_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
