"""Offline replay audit comparing legacy vtubers matching vs expanded multi-app detection."""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from robotapp.warmup import creators, nichebench as bench, seedbench  # noqa: E402
from robotapp.warmup.instagram import reel_metadata  # noqa: E402
from robotapp.warmup.niche_extract import NicheSignals, extract_niche_signals, merge_niche_signals  # noqa: E402
from robotapp.warmup.plan import niche_match, norm_handle  # noqa: E402
from robotapp.warmup.seed_steer import is_real_video_player  # noqa: E402
from robotapp.warmup.tiktok import TikTokWarmup  # noqa: E402
from robotapp.warmup.youtube import YouTubeWarmup  # noqa: E402

SAVED_ROOTS: tuple[Path, ...] = (
    ROOT / "data" / "nichebench",
    Path(r"C:\Users\child\PROJECTS\RobotApp\data\nichebench"),
    Path(r"C:\Users\child\PROJECTS\RobotApp-niche\data\nichebench"),
    Path(r"C:\Users\child\PROJECTS\RobotApp\data\s11-2026-12-14"),
    Path(r"C:\Users\child\PROJECTS\RobotApp-nsf2-fix\data\nichebench"),
    Path(r"C:\Users\child\PROJECTS\RobotApp-nsf2-yt\data\nichebench"),
)
OWN_HANDLES = frozenset({"vtubersclips70", "horalixscripts8", "vtubersclips90"})


class _ScreenSizeShim:
    def size(self) -> tuple[int, int]:
        return (1080, 2460)


@dataclass(frozen=True)
class ReplayItem:
    app: str
    surface: str
    root_name: str
    run_dir: str
    screen_file: str
    creator: str
    caption: str
    niche_text: str
    display_name: str
    audio: str
    search_topic: str
    handles: tuple[str, ...]
    ocr_text: str
    before_hit: bool
    after_hit: bool
    reason: str


def _detect_platform(dir_name: str) -> str:
    low = dir_name.lower()
    if "instagram" in low or low.startswith("ig"):
        return "instagram"
    if "tiktok" in low or low.startswith("tt"):
        return "tiktok"
    if "youtube" in low or low.startswith("yt"):
        return "youtube"
    return ""


def _surface_kind(platform: str, els: list, tt_worker: TikTokWarmup) -> str:
    if platform == "instagram":
        has_back = any(
            e.resource_id.endswith(":id/action_bar_button_back")
            or (e.desc or "").strip().casefold() == "back"
            for e in els
        )
        reels_selected = any(
            (e.resource_id.endswith(":id/clips_tab") or (e.desc or "").strip().casefold() == "reels")
            and e.selected
            for e in els
        )
        return "feed" if (reels_selected and not has_back) else "seed"
    if platform == "tiktok":
        return "feed" if tt_worker._on_foryou(els) else "seed"
    shorts_selected = any(e.says("Shorts") and e.selected for e in els)
    has_up = any(e.says("Navigate up") for e in els)
    return "feed" if (shorts_selected and not has_up) else "seed"


def _is_own(creator: str) -> bool:
    clean = norm_handle(creator)
    if not clean:
        return False
    return clean in OWN_HANDLES or any(own in clean for own in OWN_HANDLES)


def _short_dir(run_dir: str) -> str:
    parts = run_dir.split("-", 4)
    return parts[-1] if len(parts) >= 5 else run_dir


def _clean_cell(val: str, limit: int = 44) -> str:
    flat = " ".join((val or "").split()).replace("|", "/")
    if len(flat) <= limit:
        return flat
    return flat[: limit - 3] + "..."


def _caption_prefix_match(a: str, b: str) -> bool:
    """True when one caption is a truncated prefix of the other (or both match after stripping ellipsis/more)."""
    ca = re.sub(r"(?:[\u2026.]+\u2060?|\s+)(?:see\s+)?more$", "", a, flags=re.I).rstrip(" .\u2026").strip()
    cb = re.sub(r"(?:[\u2026.]+\u2060?|\s+)(?:see\s+)?more$", "", b, flags=re.I).rstrip(" .\u2026").strip()
    if ca == cb:
        return True
    if not ca or not cb:
        return True
    short, long = (ca, cb) if len(ca) <= len(cb) else (cb, ca)
    return len(short) >= 10 and long.startswith(short)


def collect_items(roots: tuple[Path, ...] = SAVED_ROOTS) -> list[ReplayItem]:
    yt_w = object.__new__(YouTubeWarmup)
    yt_w.screen = _ScreenSizeShim()
    tt_w = object.__new__(TikTokWarmup)
    tt_w.screen = _ScreenSizeShim()

    items: list[ReplayItem] = []
    for root in roots:
        if not root.is_dir():
            continue
        root_label = f"{root.parent.parent.name}/{root.name}"
        for d in sorted(p for p in root.iterdir() if p.is_dir()):
            plat = _detect_platform(d.name)
            if not plat:
                continue
            dir_records: list[dict] = []
            seen_exact: dict[tuple[str, str, str], int] = {}
            for f in sorted(d.iterdir()):
                if f.suffix != ".json":
                    continue
                if not f.name.startswith(("screen-", "read-", "gate_feed_")):
                    continue
                raw_els = bench.load_dump(f) or []
                els = bench.filter_app_elements(raw_els)
                if not els or bench.has_ad(els):
                    continue
                if not is_real_video_player(plat, els, long_form=False):
                    continue
                if plat == "instagram":
                    creator, caption = reel_metadata(els)
                elif plat == "tiktok":
                    creator, caption = tt_w._extract_meta(els)
                else:
                    creator, caption = yt_w._extract_shorts_meta(els)

                if _is_own(creator):
                    continue
                if not (creator or "").strip() and not (caption or "").strip():
                    continue
                surface = _surface_kind(plat, els, tt_w)
                norm_creator = norm_handle(creator) or (creator or "").casefold()
                norm_cap = " ".join((caption or "").casefold().split())
                dedup_key = (surface, norm_creator, norm_cap)

                sig = extract_niche_signals(
                    plat,
                    els,
                    creator=creator,
                    caption=caption,
                    screen_size=(1080, 2460),
                )

                # Merge consecutive or duplicate frames of the same item (e.g. settle, caption expand, -ocr.json).
                merge_idx = seen_exact.get(dedup_key)
                if merge_idx is None and dir_records:
                    prev = dir_records[-1]
                    if (
                        prev["surface"] == surface
                        and prev["norm_creator"] == norm_creator
                        and _caption_prefix_match(prev["norm_cap"], norm_cap)
                    ):
                        merge_idx = len(dir_records) - 1

                if merge_idx is not None:
                    rec = dir_records[merge_idx]
                    rec["sig"] = merge_niche_signals(rec["sig"], sig)
                    if len(caption) > len(rec["caption"]):
                        rec["caption"] = caption
                        rec["norm_cap"] = norm_cap
                    if not rec["creator"] and creator:
                        rec["creator"] = creator
                    if f.name.endswith("-ocr.json") and not rec["screen_file"].endswith("-ocr.json"):
                        rec["screen_file"] = f.name
                    seen_exact[dedup_key] = merge_idx
                    continue

                legacy_text = f"{creator} {caption}".strip()
                before_hit = bool(niche_match(legacy_text, seedbench.LEGACY_VTUBERS_TERMS))
                idx = len(dir_records)
                dir_records.append(
                    {
                        "surface": surface,
                        "norm_creator": norm_creator,
                        "norm_cap": norm_cap,
                        "screen_file": f.name,
                        "creator": creator,
                        "caption": caption,
                        "sig": sig,
                        "before_hit": before_hit,
                    }
                )
                seen_exact[dedup_key] = idx

            for rec in dir_records:
                sig: NicheSignals = rec["sig"]
                creator = rec["creator"]
                caption = rec["caption"]
                niche_text = sig.text or f"{creator} {caption}".strip()
                creator_ref = sig.primary_handle or creator
                reason = creators.niche_reason(
                    niche_text,
                    "vtubers",
                    creator_handle=creator_ref,
                    ocr_text=sig.ocr_text,
                )
                items.append(
                    ReplayItem(
                        app=plat,
                        surface=rec["surface"],
                        root_name=root_label,
                        run_dir=d.name,
                        screen_file=rec["screen_file"],
                        creator=creator,
                        caption=caption,
                        niche_text=niche_text,
                        display_name=sig.display_name,
                        audio=sig.audio,
                        search_topic=sig.search_topic,
                        handles=sig.handles,
                        ocr_text=sig.ocr_text,
                        before_hit=rec["before_hit"],
                        after_hit=bool(reason),
                        reason=reason,
                    )
                )
    return items


def build_hand_check(items: list[ReplayItem]) -> list[ReplayItem]:
    new_feed = [it for it in items if not it.before_hit and it.after_hit and it.surface == "feed"]
    new_seed = [it for it in items if not it.before_hit and it.after_hit and it.surface == "seed"]
    neg_candidates = [
        it
        for it in items
        if not it.after_hit
        and (
            re.search(r"zeta|hellobeacon|taotan|doron|roblox|jjk|miko|christmas|pasta|randomchef|soccer|football", it.niche_text, re.I)
            or it.surface == "feed"
        )
    ]

    picked: list[ReplayItem] = []
    seen_keys: set[tuple[str, str, str]] = set()

    def _add_many(pool: list[ReplayItem], cap: int) -> None:
        count = 0
        for it in pool:
            k = (it.app, it.run_dir, it.screen_file)
            if k in seen_keys:
                continue
            seen_keys.add(k)
            picked.append(it)
            count += 1
            if count >= cap:
                break

    _add_many(new_feed, 9)
    # Prefer diverse apps for new seed samples.
    for plat in ("instagram", "tiktok", "youtube"):
        _add_many([it for it in new_seed if it.app == plat], 2)
    # Include hard negative traps (repost badges, zeta car, hellobeacon, taotan cos, lifestyle reels).
    hard_traps = [
        it
        for it in neg_candidates
        if re.search(r"2kd_zeta|hellobeacon|taotan|roblox|jjk|uncleandrew|manganimist|bunnzy|christmas|lindsey", f"{it.creator} {it.niche_text}", re.I)
    ]
    _add_many(hard_traps, max(0, 20 - len(picked)))
    _add_many(neg_candidates, max(0, 20 - len(picked)))
    _add_many(new_seed, max(0, 20 - len(picked)))
    return picked[:20]


def main() -> int:
    parser = argparse.ArgumentParser(description="Replay saved screens and compare before vs after niche detection.")
    parser.add_argument("--roots", nargs="*", help="Optional override capture root directories")
    args = parser.parse_args()

    roots = tuple(Path(p) for p in args.roots) if args.roots else SAVED_ROOTS
    items = collect_items(roots)

    print("=== Summary (Before LEGACY_VTUBERS_TERMS vs After expanded niche_reason + extract_niche_signals) ===")
    print(f"{'App':<10} {'Surface':<8} {'Total':>6} {'Before':>8} {'After':>8} {'Delta':>7}")
    total_n = total_b = total_a = 0
    for plat in ("instagram", "tiktok", "youtube"):
        for surf in ("feed", "seed"):
            sub = [it for it in items if it.app == plat and it.surface == surf]
            b = sum(it.before_hit for it in sub)
            a = sum(it.after_hit for it in sub)
            total_n += len(sub)
            total_b += b
            total_a += a
            print(f"{plat:<10} {surf:<8} {len(sub):>6} {b:>8} {a:>8} {a - b:>+7}")
    print(f"{'TOTAL':<19} {total_n:>6} {total_b:>8} {total_a:>8} {total_a - total_b:>+7}")

    regressions = [it for it in items if it.before_hit and not it.after_hit]
    print(f"\n=== Legacy-matched regressions (before=True, after=False): {len(regressions)} ===")
    for it in regressions:
        print(f"  REGRESSION: {it.app}/{it.surface} {_short_dir(it.run_dir)}/{it.screen_file} | {it.creator} | {it.caption}")

    new_hits = [it for it in items if not it.before_hit and it.after_hit]
    print(f"\n=== All Newly Matched Items (before=False, after=True): {len(new_hits)} ===")
    for idx, it in enumerate(new_hits, 1):
        extras = " / ".join(
            part
            for part in (
                f"disp={_clean_cell(it.display_name, 30)}" if it.display_name else "",
                f"audio={_clean_cell(it.audio, 30)}" if it.audio else "",
                f"topic={_clean_cell(it.search_topic, 30)}" if it.search_topic else "",
            )
            if part
        )
        print(
            f"{idx:>3}. [{it.app}/{it.surface}] {_short_dir(it.run_dir)}/{it.screen_file} "
            f"| creator={_clean_cell(it.creator, 26)} | cap={_clean_cell(it.caption, 42)} "
            f"| reason={it.reason}" + (f" | {extras}" if extras else "")
        )

    hand = build_hand_check(items)
    print(f"\n=== 20-Item Hand-Check Audit ({len(hand)} items) ===")
    for idx, it in enumerate(hand, 1):
        verdict = f"NICHE ({it.reason})" if it.after_hit else "Off-niche"
        print(
            f"{idx:>2}. [{it.app}/{it.surface}] {_short_dir(it.run_dir)}/{it.screen_file} "
            f"| before={'Y' if it.before_hit else 'N'} -> {verdict} "
            f"| creator={_clean_cell(it.creator, 24)} | disp={_clean_cell(it.display_name, 22)} "
            f"| cap={_clean_cell(it.caption, 38)}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
