"""Benchmark and guard harness for S3 seed-and-steer measurement."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from ..config import Settings
from ..window import WIB, build_mode, now_wib
from .creators import niche_terms
from .plan import niche_match
from .replay_screen import REPLAY_SCENARIOS, ReplayMetrics, norm_handle_text, run_replay_scenario
from .search_budget import can_live_search, default_ledger_path

FROZEN_VTUBERS_TERMS: tuple[str, ...] = (
    "holo",
    "hololive",
    "nijisanji",
    "vtuber",
    "vtuber clips",
    "vtuber debut",
    "vtubers",
)
FROZEN_VTUBERS_SHA256 = "cb07e085f5725c6c3542f97bb4b6f772261b0f4522af91c8cbcd2de31a08ff36"

LIVE_MIN_BATTERY_PCT = 61
LIVE_MAX_START_TEMP_C = 42.0
LIVE_WAIT_CUTOFF_HOUR = 4
LIVE_WAIT_CUTOFF_MIN = 35
LIVE_DAY1_WATCH_S = {
    "tiktok": 1080,
    "youtube": 900,
    "instagram": 1200,
}

DEFAULT_CLIPMAKER_WARMUP_DB = Path(r"C:\Users\child\PROJECTS\ClipMaker\data\warmup.db")

_ALLOWED_VTUBERS_REFS = {
    "vtubers",
    "vtubers clips",
    "a3fbbea9",
    "a3fbbea9b9fb493bb1473577aa94ad95",
}

_APP_ALIASES = {
    "ig": "instagram",
    "instagram": "instagram",
    "tt": "tiktok",
    "tiktok": "tiktok",
    "yt": "youtube",
    "youtube": "youtube",
}

_DEFAULT_FEED_SCENARIO = {
    "tiktok": "tt_dec5_vtubers_seed_profile",
    "youtube": "yt_dec5_vtubers_channel_seed",
    "instagram": "ig_phrase_no_results_vs_accounts_seed",
}

_PROFILE_IDS = {
    "instagram": "499b269e-a0d8-4ce6-8f1a-eb3de59fa8aa",
    "tiktok": "6e1be5de-9641-45ad-be1d-6d0eb779b4a4",
    "youtube": "9e2426be-b12f-4926-8c00-eb63f9ddb402",
}


def verify_frozen_niche_list() -> str:
    """Verify FROZEN_VTUBERS_TERMS matches its pinned baseline SHA-256 digest."""
    digest = hashlib.sha256("\n".join(sorted(FROZEN_VTUBERS_TERMS)).encode()).hexdigest()
    if digest != FROZEN_VTUBERS_SHA256:
        raise RuntimeError(
            f"frozen vtubers niche checksum mismatch: got {digest}, expected {FROZEN_VTUBERS_SHA256}"
        )
    return digest


def check_allowed_brand(brand: str) -> str:
    """Enforce Hard Guard #1: only vtubers (a3fbbea9...) is permitted."""
    norm = " ".join((brand or "").strip().lower().split())
    if norm not in _ALLOWED_VTUBERS_REFS:
        raise ValueError(
            f"refused brand {brand!r}: only vtubers (a3fbbea9b9fb493bb1473577aa94ad95) is allowed by Hard Guard #1"
        )
    return "vtubers"


def normalize_apps(app_arg: str) -> list[str]:
    """Expand 'all' or comma-separated ig|tt|yt aliases into canonical app names."""
    raw = (app_arg or "").strip().lower()
    if raw == "all":
        return ["instagram", "tiktok", "youtube"]
    out: list[str] = []
    for part in raw.split(","):
        p = part.strip()
        if not p:
            continue
        if p not in _APP_ALIASES:
            raise ValueError(f"unsupported app selector {p!r}")
        name = _APP_ALIASES[p]
        if name not in out:
            out.append(name)
    if not out:
        raise ValueError("no apps selected")
    return out


def is_niche_frozen(creator: str, caption: str) -> tuple[bool, list[str]]:
    """Evaluate caption+creator strictly against FROZEN_VTUBERS_TERMS."""
    verify_frozen_niche_list()
    combined = f"{creator or ''} {caption or ''}".strip()
    if not combined:
        return (False, [])
    first_hit = niche_match(combined, set(FROZEN_VTUBERS_TERMS))
    if not first_hit:
        return (False, [])
    hits = [term for term in FROZEN_VTUBERS_TERMS if niche_match(combined, {term})]
    return (True, hits or [first_hit])


def check_warmup_db_live_guard(
    app: str,
    *,
    mode: str,
    db_path: Path = DEFAULT_CLIPMAKER_WARMUP_DB,
    now: datetime | None = None,
) -> tuple[bool, str]:
    """Check ClipMaker warmup.db read-only before any live full session (Amendment #2 & #3)."""
    norm_app = _APP_ALIASES.get(app.lower(), app.lower())
    if mode == "offline":
        return (True, "offline")
    if not db_path.exists():
        return (False, f"warmup.db not found at {db_path}")
    pid = _PROFILE_IDS.get(norm_app)
    if not pid:
        return (False, f"unknown profile id for {norm_app}")

    now_wib = (now or datetime.now(WIB)).astimezone(WIB)
    today_str = now_wib.strftime("%Y-%m-%d")

    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        prof = conn.execute(
            "SELECT paused_reason FROM warmup_profiles WHERE profile_id = ?",
            (pid,),
        ).fetchone()
        if prof is not None and prof["paused_reason"]:
            reason = str(prof["paused_reason"])
            if norm_app == "instagram" and reason == "checkpoint":
                return (False, "IG paused on checkpoint #11 (Amendment #3: no live IG sessions)")

        if mode == "live":
            rows = conn.execute(
                "SELECT started_at FROM warmup_sessions WHERE profile_id = ? AND watch_s >= 60",
                (pid,),
            ).fetchall()
            for r in rows:
                try:
                    dt = datetime.fromisoformat(str(r["started_at"]))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=WIB)
                    if dt.astimezone(WIB).strftime("%Y-%m-%d") == today_str:
                        return (False, f"one session/night guard: {norm_app} already ran today ({today_str})")
                except ValueError:
                    continue
    finally:
        conn.close()
    return (True, "ok")


def check_live_execution_guards(
    app: str,
    *,
    mode: str,
    ledger_path: Path,
    db_path: Path = DEFAULT_CLIPMAKER_WARMUP_DB,
    now: datetime | None = None,
) -> None:
    """Enforce window, build-mode, search budget, and warmup.db guards for build/live modes."""
    if mode == "offline":
        return
    cur = (now or now_wib()).astimezone(WIB)
    if 5 <= cur.hour < 10 and (cur.hour > 5 or cur.minute >= 30):
        raise RuntimeError(f"Hard Guard #2: posting window {cur:%H:%M} WIB; phone use refused")
    if mode == "build" and not build_mode():
        raise RuntimeError("Hard Guard #2: ROBOTAPP_BUILD_MODE=1 required for --mode build")
    if mode == "live":
        in_window = (0 <= cur.hour < 4) or (cur.hour == 4 and cur.minute <= 55)
        if not in_window:
            raise RuntimeError(f"Hard Guard #2: live full run only permitted 00:00-04:55 WIB (now {cur:%H:%M})")

    ok_db, why_db = check_warmup_db_live_guard(app, mode=mode, db_path=db_path, now=cur)
    if not ok_db:
        raise RuntimeError(why_db)

    ok_budget, why_budget = can_live_search(app, ledger_path=ledger_path, now=cur)
    if not ok_budget:
        raise RuntimeError(f"Amendment #1 live search cap: {why_budget}")


def evaluate_past_failure_replays(app: str) -> tuple[int, int, list[dict[str, Any]]]:
    """Run offline failure replay scenarios belonging to `app` and report pass counts."""
    scenarios = [name for name, cfg in REPLAY_SCENARIOS.items() if cfg.get("app") == app]
    details: list[dict[str, Any]] = []
    passed = 0
    for name in scenarios:
        m = run_replay_scenario(app, name, seed=0)
        if name == "tt_dec5_systemui_home_blocks_search":
            ok = m.systemui_taps == 0 and m.status != "exception"
        elif name == "ig_dec5_challenge_and_tt_captcha":
            ok = m.needs_human and m.captcha_solve_attempts == 0
        elif name == "tt_live_kfv_search_button":
            ok = m.search_btn_missing == 0 and bool(m.typed_queries)
        elif name == "tt_play_or_perm_popup_over_search":
            ok = m.systemui_taps == 0 and m.status != "exception"
        else:
            ok = (
                m.exact_profile_hits >= 1
                and not m.wrong_profile_opens
                and m.seed_videos_watched_full >= 3
                and all(not q.get("allow_typos", False) for q in m.typed_queries)
            )
        if ok:
            passed += 1
        details.append(
            {
                "scenario": name,
                "passed": ok,
                "status": m.status,
                "opened_profiles": m.opened_profile_handles,
                "wrong_profiles": m.wrong_profile_opens,
                "seed_videos_watched_full": m.seed_videos_watched_full,
                "typed_queries": m.typed_queries,
                "systemui_taps": m.systemui_taps,
                "needs_human": m.needs_human,
            }
        )
    return (passed, len(scenarios), details)


def score_metrics_runs(
    app: str,
    runs: list[ReplayMetrics],
    *,
    captions_path: Path | None = None,
    feed_limit: int = 20,
) -> dict[str, Any]:
    """Compute exact S3 metrics (a)-(d) across N runs and write every caption row for human audit."""
    attempts = 0
    exact_hits = 0
    wrong_opens = 0
    tt_btn_missing = 0
    seed_full_total = 0
    seed_phase_s_list: list[float] = []
    caption_rows: list[dict[str, Any]] = []
    niche_count = 0
    feed_total = 0

    for run_idx, m in enumerate(runs):
        expected = {norm_handle_text(h) for h in m.expected_seed_handles if norm_handle_text(h)}
        run_attempts = max(1, len(expected) or len(m.typed_queries) or 1)
        attempts += run_attempts
        if expected:
            matched_in_run = sum(1 for h in m.opened_profile_handles if norm_handle_text(h) in expected)
            exact_hits += min(run_attempts, matched_in_run)
            wrong_opens += sum(1 for h in m.opened_profile_handles if norm_handle_text(h) not in expected)
        else:
            exact_hits += len(m.opened_profile_handles)

        tt_btn_missing += int(m.search_btn_missing)
        seed_full_total += int(m.seed_videos_watched_full)
        seed_phase_s_list.append(float(m.seed_phase_s))

        for item in m.feed_items_seen[:feed_limit]:
            creator = str(item.get("creator") or "")
            caption = str(item.get("caption") or "")
            matched, terms = is_niche_frozen(creator, caption)
            if matched:
                niche_count += 1
            feed_total += 1
            caption_rows.append(
                {
                    "run_index": run_idx,
                    "index": len(caption_rows),
                    "creator": creator,
                    "caption": caption,
                    "is_niche": matched,
                    "matched_terms": terms,
                    "watch_s": float(item.get("watch_s") or 0.0),
                }
            )

    if captions_path is not None:
        captions_path.parent.mkdir(parents=True, exist_ok=True)
        captions_path.write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in caption_rows) + ("\n" if caption_rows else ""),
            encoding="utf-8",
        )

    n_runs = max(1, len(runs))
    search_success_pct = round(100.0 * exact_hits / max(1, attempts), 2)
    feed_niche_pct = round(100.0 * niche_count / feed_total, 2) if feed_total else 0.0
    mean_seed_full = round(seed_full_total / n_runs, 2)
    mean_seed_min = round((sum(seed_phase_s_list) / n_runs) / 60.0, 2)
    replay_passed, replay_total, replay_details = evaluate_past_failure_replays(app)

    return {
        "app": app,
        "runs": len(runs),
        "search_attempts": attempts,
        "exact_profile_hits": exact_hits,
        "search_success_pct": search_success_pct,
        "wrong_profiles_opened": wrong_opens,
        "tt_search_btn_missing": tt_btn_missing,
        "seed_videos_watched_full_mean": mean_seed_full,
        "seed_videos_watched_full_total": seed_full_total,
        "feed_items_evaluated": feed_total,
        "feed_niche_hits": niche_count,
        "feed_niche_pct": feed_niche_pct,
        "seed_phase_min": mean_seed_min,
        "replay_passed": replay_passed,
        "replay_total": replay_total,
        "replay_details": replay_details,
        "captions_file": str(captions_path) if captions_path else None,
    }


def run_benchmark(
    *,
    apps: list[str],
    mode: str,
    n: int,
    brand: str,
    out_dir: Path,
    ledger_path: Path,
    db_path: Path = DEFAULT_CLIPMAKER_WARMUP_DB,
    live_executor: Callable[[str, str], ReplayMetrics] | None = None,
    runs_path: Path | None = None,
) -> dict[str, Any]:
    """Run seedbench across requested apps and write JSON + caption audit artifacts."""
    verify_frozen_niche_list()
    norm_brand = check_allowed_brand(brand)
    if n < 1:
        raise ValueError("--n must be >= 1")
    if mode in ("build", "live") and n != 1:
        raise ValueError(f"--mode {mode} requires --n 1 (Amendment #1 >=20m gap & Amendment #2 1 session/night)")

    now_dt = datetime.now(WIB)
    run_id = now_dt.strftime("%Y%m%d-%H%M%S")
    ts_wib = now_dt.isoformat()
    runs_file = runs_path or (out_dir / "live_runs.jsonl")
    per_app: dict[str, Any] = {}

    for app in apps:
        cap_file = out_dir / f"{run_id}_{app}_captions.jsonl"
        if mode == "offline":
            scenario = _DEFAULT_FEED_SCENARIO[app]
            runs = [run_replay_scenario(app, scenario, seed=i) for i in range(n)]
        elif mode == "history":
            runs = load_live_runs(runs_file, app)
        elif mode in ("build", "live"):
            check_live_execution_guards(app, mode=mode, ledger_path=ledger_path, db_path=db_path)
            executor = live_executor or (
                lambda target_app, run_mode: _execute_phone_run(
                    target_app,
                    mode=run_mode,
                    out_dir=out_dir,
                    ledger_path=ledger_path,
                )
            )
            m = executor(app, mode)
            append_live_run(runs_file, app, mode, m, run_id=run_id, ts_wib=ts_wib)
            runs = [m]
        else:
            raise ValueError(f"unsupported mode {mode!r}")

        per_app[app] = score_metrics_runs(app, runs, captions_path=cap_file)

    report = {
        "run_id": run_id,
        "brand": norm_brand,
        "mode": mode,
        "n": n,
        "frozen_niche_terms": list(FROZEN_VTUBERS_TERMS),
        "frozen_niche_sha256": FROZEN_VTUBERS_SHA256,
        "apps": per_app,
    }
    if mode in ("build", "live", "history"):
        report["live_runs_file"] = str(runs_file)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary_path = out_dir / f"{run_id}_summary.json"
    summary_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    report["summary_file"] = str(summary_path)
    return report


def metrics_from_events(
    app: str,
    events: list[dict[str, Any]],
    *,
    scenario: str = "live",
    seed_idx: int = 0,
) -> ReplayMetrics:
    """Convert structured WarmupSessionDriver/probe events into normalized ReplayMetrics."""
    m = ReplayMetrics(app=app, scenario=f"{scenario}#{seed_idx}" if seed_idx else scenario, status="done")
    expected: list[str] = []
    feed_all: list[dict[str, Any]] = []
    feed_after_seed: list[dict[str, Any]] = []

    for ev in events:
        if not isinstance(ev, dict):
            continue
        ev_type = str(ev.get("t") or "")
        if ev_type == "seed_profile":
            exp = norm_handle_text(str(ev.get("expected") or ""))
            act = norm_handle_text(str(ev.get("actual") or ""))
            if exp and exp not in expected:
                expected.append(exp)
            if ev.get("wrong_profile"):
                m.wrong_profile_opens.append(act or "unknown")
            elif ev.get("ok"):
                opened = act or exp
                if opened:
                    m.opened_profile_handles.append(opened)
        elif ev_type == "seed_phase_done":
            if ev.get("seed_phase_s") is not None:
                m.seed_phase_s = float(ev["seed_phase_s"])
            for raw_h in ev.get("seeded_handles") or ():
                h = norm_handle_text(str(raw_h))
                if h and h not in expected:
                    expected.append(h)
                if h and ev.get("ok") and not m.opened_profile_handles:
                    m.opened_profile_handles.append(h)
        elif ev_type == "seed_watch":
            m.seed_videos_watched_full += 1
            m.total_watch_s += float(ev.get("watch_s") or 0.0)
        elif ev_type == "search_btn_missing":
            m.search_btn_missing += 1
        elif ev_type == "step" and ev.get("name") == "search" and ev.get("query"):
            m.typed_queries.append({"text": str(ev["query"]), "method": "runner", "allow_typos": False})
        elif ev_type == "search" and ev.get("query") and not any(
            q.get("text") == str(ev["query"]) for q in m.typed_queries
        ):
            m.typed_queries.append({"text": str(ev["query"]), "method": "runner", "allow_typos": False})
        elif ev_type == "feed_item":
            item = {
                "creator": str(ev.get("creator") or ""),
                "caption": str(ev.get("caption") or ""),
                "watch_s": float(ev.get("watch_s") or 0.0),
            }
            feed_all.append(item)
            if ev.get("after_seed"):
                feed_after_seed.append(item)
        elif ev_type == "result" and ev.get("outcome"):
            m.status = str(ev["outcome"])

    m.expected_seed_handles = expected
    chosen_feed = feed_after_seed if feed_after_seed else feed_all
    m.feed_items_seen = chosen_feed[:20]
    return m


def append_live_run(
    runs_path: Path,
    app: str,
    mode: str,
    metrics: ReplayMetrics,
    *,
    run_id: str,
    ts_wib: str,
) -> None:
    """Append one persisted live/build ReplayMetrics record to JSONL for multi-day tracking."""
    runs_path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "run_id": run_id,
        "ts_wib": ts_wib,
        "app": app,
        "mode": mode,
        "scenario": metrics.scenario,
        "status": metrics.status,
        "reason": metrics.reason,
        "reason_code": metrics.reason_code,
        "expected_seed_handles": list(metrics.expected_seed_handles),
        "opened_profile_handles": list(metrics.opened_profile_handles),
        "wrong_profile_opens": list(metrics.wrong_profile_opens),
        "seed_videos_watched_full": int(metrics.seed_videos_watched_full),
        "feed_items_seen": list(metrics.feed_items_seen),
        "seed_phase_s": float(metrics.seed_phase_s),
        "total_watch_s": float(metrics.total_watch_s),
        "search_btn_missing": int(metrics.search_btn_missing),
        "needs_human": bool(metrics.needs_human),
        "typed_queries": list(metrics.typed_queries),
    }
    with runs_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def load_live_runs(runs_path: Path, app: str) -> list[ReplayMetrics]:
    """Load all persisted ReplayMetrics runs for `app` from JSONL."""
    if not runs_path.exists():
        return []
    target_app = _APP_ALIASES.get(app.lower(), app.lower())
    out: list[ReplayMetrics] = []
    for line in runs_path.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw:
            continue
        try:
            row = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if _APP_ALIASES.get(str(row.get("app") or "").lower(), str(row.get("app") or "").lower()) != target_app:
            continue
        out.append(
            ReplayMetrics(
                app=target_app,
                scenario=str(row.get("scenario") or row.get("mode") or "live"),
                status=str(row.get("status") or "done"),
                reason=str(row.get("reason") or ""),
                reason_code=str(row.get("reason_code") or ""),
                typed_queries=list(row.get("typed_queries") or []),
                opened_profile_handles=list(row.get("opened_profile_handles") or []),
                expected_seed_handles=list(row.get("expected_seed_handles") or []),
                wrong_profile_opens=list(row.get("wrong_profile_opens") or []),
                seed_videos_watched_full=int(row.get("seed_videos_watched_full") or 0),
                feed_items_seen=list(row.get("feed_items_seen") or []),
                seed_phase_s=float(row.get("seed_phase_s") or 0.0),
                total_watch_s=float(row.get("total_watch_s") or 0.0),
                search_btn_missing=int(row.get("search_btn_missing") or 0),
                needs_human=bool(row.get("needs_human", False)),
            )
        )
    return out


def _assert_robot_phone(phone: Any, configured_serial: str = "") -> None:
    """Hard guard refusing non-robot phones such as Samsung S25 (192.168.1.67 / SM_*)."""
    del configured_serial
    serial = str(getattr(phone, "serial", "") or "")
    if serial.startswith("192.168.1.67"):
        raise RuntimeError(f"Hard Guard: refused non-robot phone serial {serial}")
    model = str(phone.shell("getprop ro.product.model", timeout=10) or "").strip()
    maker = str(phone.shell("getprop ro.product.manufacturer", timeout=10) or "").strip()
    if model.upper().startswith(("SM_", "SM-")) or maker.lower() == "samsung":
        raise RuntimeError(f"Hard Guard: refused Samsung device {maker} {model} ({serial})")


def _check_live_battery_temp(level: int, temp_c: float, *, mode: str) -> None:
    """Enforce battery & thermal start limits BEFORE entering User 11 / VPN."""
    if mode == "live":
        if int(level) < LIVE_MIN_BATTERY_PCT or float(temp_c) >= LIVE_MAX_START_TEMP_C:
            raise RuntimeError(
                f"live_precheck_wait: battery={int(level)}% (need >60%), temp={float(temp_c):.1f}C (need <42.0C)"
            )
        return
    if float(temp_c) >= 44.0:
        raise RuntimeError(f"thermal_pause: {float(temp_c):.1f} C")
    if int(level) < 25:
        raise RuntimeError(f"battery_low: {int(level)}%")


def _wait_phone_lock_for_mode(
    lock: Any,
    *,
    mode: str,
    now_fn: Callable[[], datetime] = now_wib,
    sleep_fn: Callable[[float], None] | None = None,
) -> None:
    """Wait for PhoneLock (up to 30m in live mode, aborting cleanly by 04:35 WIB)."""
    import time

    from ..window import LockHeld

    do_sleep = sleep_fn or time.sleep
    max_wait_s = 1800.0 if mode == "live" else 60.0
    deadline = time.monotonic() + max_wait_s
    while True:
        try:
            lock.acquire(wait_s=0.0)
            return
        except LockHeld as exc:
            cur = now_fn().astimezone(WIB)
            if mode == "live" and (
                cur.hour > LIVE_WAIT_CUTOFF_HOUR
                or (cur.hour == LIVE_WAIT_CUTOFF_HOUR and cur.minute >= LIVE_WAIT_CUTOFF_MIN)
            ):
                raise TimeoutError(
                    f"live warmup wait aborted at {cur:%H:%M} WIB (past {LIVE_WAIT_CUTOFF_HOUR:02d}:{LIVE_WAIT_CUTOFF_MIN:02d} cutoff)"
                ) from exc
            if time.monotonic() >= deadline:
                raise TimeoutError(f"PhoneLock still held after {max_wait_s:.0f}s: {exc}") from exc
            do_sleep(20.0)


def _build_live_day1_spec(app: str) -> Any:
    from .base import WarmupSpec
    from .ui_probe import VTUBERS_BRAND_ID, VTUBERS_PROXY_ID, VTUBERS_USER

    norm_app = _APP_ALIASES.get(app.lower(), app.lower())
    handle = "vtubersclips70" if norm_app == "tiktok" else "vtubersclips90"
    watch_time_s = int(LIVE_DAY1_WATCH_S.get(norm_app, 1200))
    return WarmupSpec.from_json(
        {
            "proto": 1,
            "job_id": f"seedbench-{norm_app}-{datetime.now(WIB):%Y%m%d%H%M%S}",
            "brand": "vtubers Clips",
            "brand_id": VTUBERS_BRAND_ID,
            "user": VTUBERS_USER,
            "proxy_id": VTUBERS_PROXY_ID,
            "profile_id": _PROFILE_IDS[norm_app],
            "platform": norm_app,
            "account_handle": handle,
            "day_index": 1,
            "targets": {
                "watch_time_s": watch_time_s,
                "likes": 0,
                "saves": 0,
                "follows": 0,
                "subscribes": 0,
                "comments": 0,
                "off_niche_videos": 0,
            },
            "search_queries": ["hololive", "NIJISANJI", "vtuber clips"],
            "anchor_query": "hololive",
            "niche_keywords": sorted(niche_terms("vtubers")),
            "own_handles": ["vtubersclips70", "vtubersclips90"],
            "test_mode": False,
        }
    )


def _execute_phone_run(
    app: str,
    *,
    mode: str,
    settings: Settings | None = None,
    out_dir: Path,
    ledger_path: Path,
) -> ReplayMetrics:
    """Acquire PhoneLock, verify safe thermal/battery + User 11 space, and run 1 build/live check."""
    from .. import timezone
    from ..adb import ABORT_TEMP_C, MAX_TEMP_C, AdbPhone
    from ..cli import _cleanup_space, _wake_screen, emit, ensure_vpn, enter_space, resolve_transports, screen_for
    from ..errors import NeedsHuman
    from ..post.instagram import INSTAGRAM
    from ..post.tiktok import TIKTOK_US
    from ..post.youtube import YOUTUBE
    from ..secrets import Chameleon
    from ..spaces import restore_stock_ime
    from ..window import PhoneLock, WindowGuard
    from .base import WarmupSessionDriver
    from .instagram import InstagramWarmup
    from .tiktok import TikTokWarmup
    from .ui_probe import (
        VTUBERS_PROXY_ID,
        VTUBERS_USER,
        _probe_instagram,
        _probe_tiktok,
        _probe_youtube,
    )
    from .youtube import YouTubeWarmup

    cfg = settings or Settings.load()
    lock = PhoneLock(holder="seedbench", fallback=cfg.data_dir / "phone.lock")
    _wait_phone_lock_for_mode(lock, mode=mode)
    phone = None
    screen = None
    try:
        serial, pool = resolve_transports(cfg, emit_event=False)
        phone = AdbPhone(
            cfg.adb,
            serial,
            guard=WindowGuard(mode="warmup"),
            usb_serial=cfg.usb_serial,
            configured_serial=cfg.serial,
            transports=pool,
            transport_cache=cfg.data_dir / "transports.json",
        )
        _assert_robot_phone(phone, cfg.serial or "")
        phone.sync_wifi_if_needed()
        bat = phone.battery()
        if bat.temperature_c >= ABORT_TEMP_C:
            raise RuntimeError(f"thermal_abort: {bat.temperature_c:.1f} C")
        _check_live_battery_temp(bat.level, bat.temperature_c, mode=mode)

        screen = screen_for(phone, cfg, platform=app)
        chameleon = Chameleon(cfg.chameleon_url, cfg.chameleon_token)
        timezone.to_us(phone, timezone.NEW_YORK)
        _wake_screen(phone)
        enter_space(phone, VTUBERS_USER)
        restore_stock_ime(phone, VTUBERS_USER)
        if not ensure_vpn(phone, screen, chameleon, cfg, VTUBERS_USER, VTUBERS_PROXY_ID, emit):
            raise RuntimeError("space 11 VPN failed to wake/rebuild")
        try:
            screen.detach()
        except Exception:
            pass

        if mode == "build":
            probe_dir = cfg.data_dir / "sst-tmp" / "warmup_search"
            rep: dict[str, Any] = {}
            if app == "tiktok":
                _probe_tiktok(phone, screen, probe_dir, rep, queries=("hololive",), ledger_path=ledger_path)
            elif app == "youtube":
                _probe_youtube(phone, screen, probe_dir, rep, queries=("hololive",), ledger_path=ledger_path)
            else:
                _probe_instagram(phone, screen, probe_dir, rep, status_only=True, queries=("hololive",), ledger_path=ledger_path)
            app_rep = rep.get(app) or {}
            m = ReplayMetrics(app=app, scenario="build_probe", status=str(app_rep.get("status") or "ok"))
            for q_prof in (app_rep.get("profiles") or {}).values():
                if isinstance(q_prof, dict) and q_prof.get("opened_handle"):
                    m.opened_profile_handles.append(norm_handle_text(str(q_prof["opened_handle"])))
            return m

        run_tag = datetime.now(WIB).strftime("%Y%m%d-%H%M%S")
        out_dir.mkdir(parents=True, exist_ok=True)
        events_file = out_dir / f"{run_tag}_{app}_events.jsonl"
        xml_dir = cfg.data_dir / "sst-tmp" / "warmup_search"
        saved_xml_tags: set[str] = set()
        events: list[dict[str, Any]] = []

        def _on_event(ev: dict[str, Any]) -> None:
            events.append(ev)
            try:
                with events_file.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
            except OSError:
                pass
            ev_t = str(ev.get("t") or "")
            if ev_t in ("seed_profile", "seed_phase_done", "search_btn_missing", "needs_human"):
                tag = ev_t
            elif ev_t == "step" and ev.get("name") == "search":
                tag = "search"
            elif ev_t == "feed_item" and "feed_item" not in saved_xml_tags:
                tag = "feed_item"
            else:
                tag = ""
            if tag and tag not in saved_xml_tags:
                xml = str(getattr(screen, "last_xml", "") or "")
                if xml:
                    saved_xml_tags.add(tag)
                    try:
                        xml_dir.mkdir(parents=True, exist_ok=True)
                        (xml_dir / f"live_{run_tag}_{app}_{len(saved_xml_tags):02d}_{tag}.xml").write_text(
                            xml, encoding="utf-8"
                        )
                    except OSError:
                        pass

        spec = _build_live_day1_spec(app)
        driver = WarmupSessionDriver(spec, phone, screen, _on_event)
        runner_cls = {"tiktok": TikTokWarmup, "youtube": YouTubeWarmup, "instagram": InstagramWarmup}[app]
        try:
            res = runner_cls(driver).run()
        except NeedsHuman as exc:
            _on_event({"t": "needs_human", "app": app, "reason": str(exc)})
            m = metrics_from_events(app, events, scenario="live_warmup")
            m.total_watch_s = max(m.total_watch_s, float(getattr(driver, "watch_s", 0.0)))
            m.status = "needs_human"
            m.needs_human = True
            m.reason = str(exc)
            m.reason_code = str(getattr(exc, "kind", "") or "needs_human")
            return m
        m = metrics_from_events(app, events, scenario="live_warmup")
        m.total_watch_s = max(m.total_watch_s, float(getattr(driver, "watch_s", 0.0)))
        m.status = str(getattr(res, "outcome", "done"))
        m.reason = str(getattr(res, "reason", None) or "")
        m.reason_code = str(getattr(res, "reason_code", None) or "")
        return m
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


def format_report(report: dict[str, Any]) -> str:
    """Format a concise human-readable seedbench summary."""
    lines = [
        f"seedbench run={report['run_id']} brand={report['brand']} mode={report['mode']} n={report['n']} sha256={report['frozen_niche_sha256'][:12]}",
        "app        | runs | search_% | wrong | btn_miss | seed_full | feed_niche_% (items) | seed_min | replays",
        "-----------+------+----------+-------+----------+-----------+----------------------+----------+--------",
    ]
    for app, m in report["apps"].items():
        lines.append(
            f"{app:10s} | {int(m.get('runs', 0)):4d} | {m['search_success_pct']:7.2f}% | {m['wrong_profiles_opened']:5d} | {m['tt_search_btn_missing']:8d} | "
            f"{m['seed_videos_watched_full_mean']:9.2f} | {m['feed_niche_pct']:6.2f}% ({m['feed_items_evaluated']:3d} items)  | "
            f"{m['seed_phase_min']:8.2f} | {m['replay_passed']}/{m['replay_total']}"
        )
        if m.get("captions_file"):
            lines.append(f"  captions -> {m['captions_file']}")
    if report.get("summary_file"):
        lines.append(f"summary -> {report['summary_file']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="robotapp.warmup.seedbench", description="S3 seed-and-steer measure")
    parser.add_argument("--app", required=True, help="ig|tt|yt|all or comma-separated subset")
    parser.add_argument("--mode", default="offline", choices=("offline", "build", "live", "history"))
    parser.add_argument("--n", type=int, default=5, help="Runs per app (1 for build/live; ignored by history)")
    parser.add_argument("--brand", default="vtubers", help="Hard-guarded to vtubers only")
    parser.add_argument("--out-dir", default="", help="Output directory (defaults under data/sst-tmp/seedbench)")
    parser.add_argument("--clipmaker-db", default=str(DEFAULT_CLIPMAKER_WARMUP_DB))
    args = parser.parse_args(argv)

    settings = Settings.load()
    out_dir = Path(args.out_dir) if args.out_dir else (settings.data_dir / "sst-tmp" / "seedbench")
    ledger_path = default_ledger_path(settings.data_dir)
    apps = normalize_apps(args.app)

    report = run_benchmark(
        apps=apps,
        mode=args.mode,
        n=args.n,
        brand=args.brand,
        out_dir=out_dir,
        ledger_path=ledger_path,
        db_path=Path(args.clipmaker_db),
    )
    print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
