"""Benchmark and guard harness for S3 seed-and-steer measurement."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import Settings
from ..window import WIB
from .creators import niche_terms
from .plan import niche_match
from .replay_screen import REPLAY_SCENARIOS, ReplayMetrics, norm_handle_text, run_replay_scenario

LEGACY_VTUBERS_TERMS: tuple[str, ...] = (
    "holo",
    "hololive",
    "nijisanji",
    "vtuber",
    "vtuber clips",
    "vtuber debut",
    "vtubers",
)
LEGACY_VTUBERS_SHA256 = "cb07e085f5725c6c3542f97bb4b6f772261b0f4522af91c8cbcd2de31a08ff36"

FROZEN_VTUBERS_TERMS: tuple[str, ...] = (
    "achichi mela",
    "ahoy vtuber",
    "ahoyvtuber",
    "airani iofifteen",
    "akai haato",
    "aki rosenthal",
    "amane kanata",
    "anya melfissa",
    "autofister",
    "ayunda risu",
    "azki",
    "baelz",
    "baerys",
    "biboo",
    "bipsquamp",
    "cecilia immergreen",
    "ceres fauna",
    "chibidoki",
    "dokibird",
    "elira pendora",
    "elizabeth rose bloodflame",
    "envtuber",
    "fbkfoxhololive",
    "filian",
    "finana ryugu",
    "fuwamoco",
    "fuwawa",
    "fuwawa abyssgard",
    "gawr gura",
    "gigi murin",
    "haachama",
    "hakos baelz",
    "hakui koyori",
    "henya the genius",
    "himemori luna",
    "holo",
    "holoadvent",
    "holocouncil",
    "holocure",
    "holoen",
    "holoexpo",
    "holofes",
    "hologra",
    "holoid",
    "holojp",
    "holojustice",
    "hololive",
    "hololive dev_is",
    "hololive english",
    "hololive flow glow",
    "hololive gamers",
    "hololive indonesia",
    "hololive production",
    "hololive regloss",
    "holomem",
    "holomems",
    "holomyth",
    "holopromise",
    "holoro",
    "holostars",
    "holotori",
    "holox",
    "hoshimachi suisei",
    "houshou marine",
    "hyakuto kyoko",
    "ichijou ririka",
    "idvtuber",
    "ike eveland",
    "inugami korone",
    "ironmouse",
    "isaki riona",
    "jpvtuber",
    "juufuutei raden",
    "kaela kovalskia",
    "kazama iroha",
    "kikirara vivi",
    "kiryu coco",
    "kobo kanaeru",
    "koganei niko",
    "korone inugami",
    "koseki bijou",
    "kowkarot",
    "kronies",
    "kronii",
    "kronmei",
    "kson",
    "kureiji ollie",
    "la+ darknesss",
    "laplus darknesss",
    "lizrose_holoen",
    "luca kaneshiro",
    "mikeneko",
    "minato aqua",
    "mizumiya su",
    "mococo",
    "mococo abyssgard",
    "momenzu",
    "momenzuvt",
    "momosuzu nene",
    "moona hoshinova",
    "mori calliope",
    "murasaki shion",
    "mysta rias",
    "nakiri ayame",
    "nanashi mumei",
    "natsuiro matsuri",
    "nekomata okayu",
    "neoporte",
    "nerissa ravencroft",
    "neuro-sama",
    "neurosama",
    "nijien",
    "nijijp",
    "nijisanji",
    "ninomae ina'nis",
    "ninomae inanis",
    "okakoro",
    "okayu nekomata",
    "oll13k",
    "omaru polka",
    "ookami mio",
    "oozora subaru",
    "otonose kanade",
    "ouro kronii",
    "pavolia reine",
    "pebblesonaa",
    "pekomiko",
    "pekora",
    "phase connect",
    "phaseconnect",
    "pomu rainpuff",
    "raora",
    "raora panthera",
    "rindo chihaya",
    "robocosan",
    "sakamata chloe",
    "sakura miko",
    "sashimi clips",
    "sashimiclips",
    "scarle yonaguni",
    "selen tatsuki",
    "shiori novella",
    "shirakami fubuki",
    "shiranui flare",
    "shirogane noel",
    "shishiro botan",
    "shu yamino",
    "shylily",
    "simpostingch",
    "sorashina sopia",
    "sushi clips",
    "sushihololiveclips",
    "suzuna tsuzuri",
    "takamori",
    "takanashi kiara",
    "takane lui",
    "takopon clips",
    "takoponclips",
    "todoroki hajime",
    "tokino sora",
    "tokoyami towa",
    "tsunomaki watame",
    "usada pekora",
    "vestia zeta",
    "vox akuma",
    "vshojo",
    "vspo",
    "vtengoku",
    "vtube tengoku",
    "vtuber",
    "vtuber clips",
    "vtuber debut",
    "vtubers",
    "vtuber切り抜き",
    "vtubing",
    "vチューバー",
    "vチューバー切り抜き",
    "watson amelia",
    "yukihana lamy",
    "yuzuki choco",
    "zentreya",
    "がうる・ぐら",
    "こぼ・かなえる",
    "さくらみこ",
    "ときのそら",
    "にじさんじ",
    "にじさんじ切り抜き",
    "はあちゃま",
    "ぶいすぽ",
    "ぶいすぽっ",
    "ぶいすぽ切り抜き",
    "アイラニ・イオフィフティーン",
    "アキ・ローゼンタール",
    "アユンダ・リス",
    "アーニャ・メルフィッサ",
    "エリザベス・ローズ・ブラッドフレイム",
    "オーロ・クロニー",
    "カエラ・コヴァルスキア",
    "クレイジー・オリー",
    "シオリ・ノヴェラ",
    "ジジ・ムリン",
    "セシリア・イマーグリーン",
    "セレス・ファウナ",
    "ネオポルテ",
    "ネリッサ・レイヴンクロフト",
    "ハコス・ベールズ",
    "バーチャルyoutuber",
    "パヴォリア・レイネ",
    "フワワ・アビスガード",
    "ブイチューバー",
    "ベスティア・ゼータ",
    "ホロぐら",
    "ホロスタ",
    "ホロスターズ",
    "ホロメン",
    "ホロライブ",
    "ホロライブ切り抜き",
    "ホロ切り抜き",
    "ムーナ・ホシノヴァ",
    "モココ・アビスガード",
    "ラオーラ・パンテーラ",
    "ラプラス・ダークネス",
    "ロボ子さん",
    "ワトソン・アメリア",
    "一伊那尓栖",
    "一条莉々華",
    "七詩ムメイ",
    "不知火フレア",
    "儒烏風亭らでん",
    "兎田ぺこら",
    "博衣こより",
    "古石ビジュー",
    "夏色まつり",
    "大神ミオ",
    "大空スバル",
    "天音かなた",
    "姫森ルーナ",
    "宙科そぴあ",
    "宝鐘マリン",
    "小鳥遊キアラ",
    "尾丸ポルカ",
    "常闇トワ",
    "戌神ころね",
    "星街すいせい",
    "桃鈴ねね",
    "桐生ココ",
    "森カリオペ",
    "水宮枢",
    "沙花叉クロヱ",
    "湊あくあ",
    "熱千めら",
    "猫又おかゆ",
    "獅白ぼたん",
    "癒月ちょこ",
    "白上フブキ",
    "白銀ノエル",
    "百灯キョーコ",
    "百鬼あやめ",
    "紫咲シオン",
    "綺々羅々ヴィヴィ",
    "虎金妃笑虎",
    "角巻わため",
    "赤井はあと",
    "輪堂千速",
    "轟はじめ",
    "鈴鳴つづり",
    "雪花ラミィ",
    "音乃濑奏",
    "音乃瀬奏",
    "響咲リオナ",
    "風真いろは",
    "鷹嶺ルイ",
)
FROZEN_VTUBERS_SHA256 = "8b57d8da3dc9aed256c1e5d89b114932e4c546f68fe6dfce75e6ea19b1310679"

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
        run_attempts = max(1, len(m.expected_seed_handles) or len(m.typed_queries) or 1)
        attempts += run_attempts
        if expected:
            matched_in_run = sum(1 for h in m.opened_profile_handles if norm_handle_text(h) in expected)
            exact_hits += min(run_attempts, matched_in_run)
        else:
            exact_hits += min(run_attempts, len(m.opened_profile_handles))
        inferred_wrong = sum(1 for h in m.opened_profile_handles if expected and norm_handle_text(h) not in expected)
        wrong_opens += max(inferred_wrong, len(m.wrong_profile_opens))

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
    runs_path: Path | None = None,
    robot_db: Path | None = None,
) -> dict[str, Any]:
    """Run seedbench across requested apps and write JSON + caption audit artifacts."""
    verify_frozen_niche_list()
    norm_brand = check_allowed_brand(brand)
    if n < 1:
        raise ValueError("--n must be >= 1")
    now_dt = datetime.now(WIB)
    run_id = now_dt.strftime("%Y%m%d-%H%M%S")
    runs_file = runs_path or (out_dir / "live_runs.jsonl")
    per_app: dict[str, Any] = {}

    for app in apps:
        cap_file = out_dir / f"{run_id}_{app}_captions.jsonl"
        if mode == "offline":
            scenario = _DEFAULT_FEED_SCENARIO[app]
            runs = [run_replay_scenario(app, scenario, seed=i) for i in range(n)]
        elif mode == "history" and robot_db is not None:
            runs = load_scheduled_runs(robot_db, app)
        elif mode == "history":
            runs = load_live_runs(runs_file, app)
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
    if mode == "history":
        report["history_source"] = str(robot_db or runs_file)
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
        if ev_type == "seed_search_attempt":
            target = norm_handle_text(str(ev.get("expected") or ""))
            if target:
                expected.append(target)
        elif ev_type == "seed_profile":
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
            if not m.seed_phase_s and ev.get("seed_phase_s") is not None:
                m.seed_phase_s = float(ev["seed_phase_s"])
            for raw_h in ev.get("seeded_handles") or ():
                h = norm_handle_text(str(raw_h))
                if h and h not in expected:
                    expected.append(h)
                if h and ev.get("ok") and not m.opened_profile_handles:
                    m.opened_profile_handles.append(h)
        elif ev_type == "seed_watch":
            m.seed_videos_watched_full += int(ev.get("full_watch", True))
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
        elif ev_type in {"result", "warmup_done"} and ev.get("outcome"):
            m.status = str(ev["outcome"])
            m.total_watch_s = float(ev.get("watch_s") or m.total_watch_s)

    m.expected_seed_handles = expected
    chosen_feed = feed_after_seed if feed_after_seed else feed_all
    m.feed_items_seen = chosen_feed[:20]
    return m


def load_scheduled_runs(db_path: Path, app: str) -> list[ReplayMetrics]:
    """Read stamped vtubers warmup evidence from the native job journal."""
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(
            """
            SELECT jobs.id, journal.detail FROM journal JOIN jobs ON jobs.id = journal.job_id
            WHERE jobs.kind = 'warmup' AND journal.event = 'warmup_seed_evidence'
                AND journal.platform = ? AND json_extract(jobs.payload, '$.brand_id') = ?
            ORDER BY journal.id
            """,
            (app, "a3fbbea9b9fb493bb1473577aa94ad95"),
        ).fetchall()
    return [metrics_from_events(app, json.loads(detail)["events"], scenario=job_id) for job_id, detail in rows]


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
    parser.add_argument("--mode", default="offline", choices=("offline", "history"))
    parser.add_argument("--n", type=int, default=5, help="Replay runs per app (ignored by history)")
    parser.add_argument("--brand", default="vtubers", help="Hard-guarded to vtubers only")
    parser.add_argument("--out-dir", default="", help="Output directory (defaults under data/sst-tmp/seedbench)")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--runs-file", type=Path, help="Read an existing JSONL history report")
    source.add_argument("--robot-db", type=Path, help="Read scheduled warmup evidence from the RobotApp journal")
    args = parser.parse_args(argv)

    out_dir = Path(args.out_dir) if args.out_dir else (Settings().data_dir / "sst-tmp" / "seedbench")
    apps = normalize_apps(args.app)

    report = run_benchmark(
        apps=apps,
        mode=args.mode,
        n=args.n,
        brand=args.brand,
        out_dir=out_dir,
        runs_path=args.runs_file,
        robot_db=args.robot_db,
    )
    print(format_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
