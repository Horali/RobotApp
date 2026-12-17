"""Standalone guarded YouTube recovery route from blank Litho Shorts grids.

Detects an unclickable 2x2 Litho Shorts grid (e.g. ``postland_yt_stream``
``screen-0028``) without tapping blank coordinates, backs out to retained
same-query results, and routes to an exact visible authorized channel (and its
``Shorts`` tab) or clickable Shorts shelf tile through an unmodified
``GuardedScreen``.

Never loosens the brand allowlist, never invents click targets on blank tiles,
and never grants identity, player, or search credit without real post-state.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from ..post.youtube import YOUTUBE
from ..ui import Element
from .base import filter_app_elements, is_safe_warmup_target
from .creators import platform_seed_allowlist
from .nichebench import OPTIONAL_WRITE, PERMANENT_BLOCK, PUBLISH_IDS, WRITE_IDS
from .plan import is_own_account
from .seed_steer import handles_equal, norm_handle_strict, strip_bidi
from .youtube import (
    YouTubeWarmup,
    _LITHO_AD_RE,
    _LITHO_OVERLAY_REJECT,
    _YT_HANDLE_RE,
    _youtube_header_handles,
)

_EXTRA_PROTECTED_PREFIXES = (
    "become a member",
    "members only",
    "action menu",
    "more actions",
    "more options",
    "not interested",
    "report",
    "feedback",
    "sign in",
    "open with",
    "google play store",
    "palm store",
)
_SHORTS_SHELF_SUFFIXES = (" - play short", " - shorts", ", shorts")
_EXACT_OVERLAY_LABELS = _LITHO_OVERLAY_REJECT - {"action menu", "more options"}


@dataclass(frozen=True)
class GuardedRouteTarget:
    """An exact visible, clickable, authorized target on retained YouTube results."""

    kind: str  # "channel" | "shorts_shelf"
    element: Element
    handle: str
    title: str
    query: str


@dataclass(frozen=True)
class GuardedRecoveryResult:
    """Structured outcome of guarded blank-grid recovery; never pre-credits post-state."""

    ok: bool
    reason: str
    route_kind: str = ""
    backed_out: bool = False
    verified_handle: str = ""
    target_tapped: bool = False
    player_verified: bool = False
    search_credit: bool = False
    playable_tiles: int = 0
    provenance: str = "runtime"


def _norm(text: str) -> str:
    return " ".join(strip_bidi(text or "").casefold().split())


def element_fingerprint(element: Element) -> tuple[str, tuple[int, int, int, int]]:
    """Stable fingerprint for stale-row rejection."""
    return (_norm(element.desc or element.text), tuple(element.bounds))


def _overlaps(a: tuple[int, int, int, int], b: tuple[int, int, int, int], pad: int = 0) -> bool:
    return not (a[2] <= b[0] + pad or b[2] <= a[0] + pad or a[3] <= b[1] + pad or b[3] <= a[1] + pad)


def _is_protected_control(element: Element) -> bool:
    """Mirror GuardedScreen's protected-control rules plus channel/row write/menu controls."""
    rid = element.resource_id or ""
    control = rid.rsplit("/", 1)[-1]
    if rid.startswith("com.android.systemui:") or control in PUBLISH_IDS or control in WRITE_IDS:
        return True
    for raw in (element.text, element.desc):
        label = _norm(raw)
        if not label:
            continue
        if PERMANENT_BLOCK.match(label) or OPTIONAL_WRITE.match(label):
            return True
        if label.startswith(_EXTRA_PROTECTED_PREFIXES):
            return True
    return False


def _element_overlaps_protected(target: Element, elements: list[Element]) -> bool:
    """Return True if tapping `target` could hit a protected control at or near its center."""
    cx, cy = target.center
    tx1, ty1, tx2, ty2 = target.bounds
    tw = max(1, tx2 - tx1)
    th = max(1, ty2 - ty1)
    safe_box = (
        int(tx1 + tw * 0.20),
        int(ty1 + th * 0.20),
        int(tx2 - tw * 0.20),
        int(ty2 - th * 0.20),
    )
    for other in elements:
        if other is target or not other.area:
            continue
        if not _is_protected_control(other):
            continue
        ox1, oy1, ox2, oy2 = other.bounds
        if ox1 <= cx < ox2 and oy1 <= cy < oy2:
            return True
        if safe_box[0] < safe_box[2] and safe_box[1] < safe_box[3] and _overlaps(safe_box, other.bounds):
            return True
    return False


def _safe_channel_row_target(target: Element, elements: list[Element]) -> Element | None:
    """Return a safe clickable target for a channel row, trimming right-side protected controls."""
    if _is_protected_control(target):
        return None
    if not _element_overlaps_protected(target, elements):
        return target
    tx1, ty1, tx2, ty2 = target.bounds
    if (tx2 - tx1) < 400:
        return None
    overlapping = [
        other
        for other in elements
        if other is not target
        and other.area
        and _is_protected_control(other)
        and _overlaps(target.bounds, other.bounds)
    ]
    if not overlapping or not all(other.bounds[0] > tx1 + 160 for other in overlapping):
        return None
    new_right = min(other.bounds[0] for other in overlapping) - 40
    if (new_right - tx1) < 120:
        return None
    trimmed = replace(target, bounds=(tx1, ty1, new_right, ty2))
    if _is_protected_control(trimmed) or _element_overlaps_protected(trimmed, elements):
        return None
    return trimmed


def _read_search_query(elements: list[Element]) -> str:
    query_el = next((e for e in elements if e.resource_id.endswith(":id/search_query")), None)
    if query_el is None:
        return ""
    return _norm(query_el.text or query_el.desc)


def _has_blocking_overlay(elements: list[Element], height: int) -> bool:
    for e in elements:
        if e.resource_id.endswith((":id/search_edit_text", ":id/filter_dialog_content")):
            return True
        if not e.area:
            continue
        for raw in (e.text, e.desc):
            low = _norm(raw)
            if not low:
                continue
            if low in _EXACT_OVERLAY_LABELS and not (
                e.bounds[1] >= height * 0.85
                or e.resource_id.endswith((":id/search_query", ":id/search_clear"))
            ):
                return True
    return False


def _results_container(elements: list[Element], width: int, height: int) -> Element | None:
    res = next((e for e in elements if e.resource_id.endswith(":id/results") and e.area > 0), None)
    if res is None:
        return None
    rx1, ry1, rx2, ry2 = res.bounds
    if (
        (rx2 - rx1) < width * 0.88
        or ry1 < height * 0.08
        or ry2 > height * 0.96
        or (ry2 - ry1) < height * 0.45
    ):
        return None
    return res


def _has_results_ad(elements: list[Element], res_bounds: tuple[int, int, int, int]) -> bool:
    for e in elements:
        if not e.area or not _overlaps(e.bounds, res_bounds):
            continue
        low = _norm(f"{e.text} {e.desc}")
        if low and _LITHO_AD_RE.search(low):
            return True
    return False


def is_blank_litho_shorts_grid(
    elements: list[Element],
    size: tuple[int, int],
    *,
    expected_query: str,
) -> bool:
    """Return True iff `elements` is a same-query blank 2x2 Litho Shorts grid with no clickable cards."""
    want_q = _norm(expected_query)
    if not want_q:
        return False
    width, height = size
    app_els = filter_app_elements(elements)
    if _read_search_query(app_els) != want_q:
        return False
    if _has_blocking_overlay(app_els, height):
        return False
    res_box = _results_container(app_els, width, height)
    if res_box is None:
        return False
    rx1, ry1, rx2, ry2 = res_box.bounds

    # If any real clickable non-ad video/channel card already exists inside :id/results,
    # it is not a blank Litho grid (ignore tiny filter chips and ad/Sponsored banners).
    for e in app_els:
        if not e.area or not e.enabled or not e.clickable:
            continue
        if not (e.bounds[1] >= ry1 and e.bounds[3] <= ry2):
            continue
        lbl = _norm(f"{e.text} {e.desc}")
        if not lbl or _LITHO_AD_RE.search(lbl):
            continue
        cw, ch = e.bounds[2] - e.bounds[0], e.bounds[3] - e.bounds[1]
        if cw >= width * 0.25 and ch >= 120:
            return False

    seen: set[tuple[int, int, int, int]] = set()
    blank_tiles: list[Element] = []
    for e in app_els:
        if not e.enabled or e.clickable or e.text or e.desc or e.resource_id or not e.area:
            continue
        x1, y1, x2, y2 = e.bounds
        if not (rx1 - 2 <= x1 < x2 <= rx2 + 2 and ry1 - 2 <= y1 < y2 <= ry2 + 2):
            continue
        tw, th = x2 - x1, y2 - y1
        if not (width * 0.40 <= tw <= width * 0.54 and height * 0.22 <= th <= height * 0.55 and th > tw * 1.15):
            continue
        if not (x2 <= width * 0.52 or x1 >= width * 0.48):
            continue
        b_key = (x1, y1, x2, y2)
        if b_key not in seen:
            seen.add(b_key)
            blank_tiles.append(e)
    has_left = any(t.center[0] < width * 0.5 for t in blank_tiles)
    has_right = any(t.center[0] >= width * 0.5 for t in blank_tiles)
    return len(blank_tiles) >= 2 and has_left and has_right


def resolve_authorized_identities(
    worker: YouTubeWarmup,
    identities: dict[str, str] | None = None,
) -> dict[str, str]:
    """Return strict allowlisted YouTube identities (never expanding beyond platform_seed_allowlist)."""
    allowlist = platform_seed_allowlist(worker.driver.brand_ref(), "youtube")
    own = worker._own_handles()
    if identities is None:
        return {
            norm_handle_strict(handle): str(meta.get("verified_title") or "")
            for handle, meta in allowlist.items()
            if handle and not is_own_account(handle, own)
        }
    resolved: dict[str, str] = {}
    for raw_handle, raw_title in identities.items():
        h = norm_handle_strict(raw_handle)
        if not h or h not in allowlist or is_own_account(h, own):
            continue
        resolved[h] = raw_title or str(allowlist[h].get("verified_title") or "")
    return resolved


def _sponsored_boxes(elements: list[Element]) -> list[tuple[int, int, int, int]]:
    return [
        e.bounds
        for e in elements
        if e.area
        and any(_LITHO_AD_RE.search(_norm(v)) for v in (e.text, e.desc) if v)
    ]


def _inside_boxes(el: Element, boxes: list[tuple[int, int, int, int]]) -> bool:
    cx, cy = el.center
    return any(x1 <= cx <= x2 and y1 <= cy <= y2 for x1, y1, x2, y2 in boxes)


def _match_authorized_shorts_shelf_handle(
    label: str,
    identities: dict[str, str],
) -> str | None:
    """Match a clickable Shorts shelf tile strictly to an allowlisted identity."""
    low = _norm(label)
    if not low or "members only" in low or _LITHO_AD_RE.search(low):
        return None
    handles = {norm_handle_strict(m.group(1)) for m in _YT_HANDLE_RE.finditer(low)}
    if handles:
        matched = [h for h in identities if h in handles]
        return matched[0] if len(matched) == 1 and len(handles) == 1 else None
    # First check full bounded verified titles (preserving hyphenated titles like "hololive ホロライブ - VTuber Group").
    for handle, title in identities.items():
        for vt in YouTubeWarmup._verified_title_variants(title):
            if vt and re.search(rf"(?:^|[\s\-•·|,]){re.escape(vt)}(?:$|\s*[-•·|,])", low):
                return handle
    segments = [seg.strip() for seg in re.split(r"\s*[-•·|]\s*", low) if seg.strip()]
    for handle, title in identities.items():
        vt = _norm(title)
        if vt and any(seg == vt or YouTubeWarmup._matches_verified_channel_name(seg, title) for seg in segments):
            return handle
    return None


def _find_retained_target_with_reason(
    worker: YouTubeWarmup,
    elements: list[Element],
    *,
    expected_query: str,
    identities: dict[str, str],
    filtered: bool = False,
    stale_fingerprints: set[tuple[str, tuple[int, int, int, int]]] | None = None,
) -> tuple[GuardedRouteTarget | None, str]:
    want_q = _norm(expected_query)
    if not want_q:
        return None, "wrong_query"
    width, height = worker.screen.size()
    app_els = filter_app_elements(elements)
    if not app_els:
        return None, "no_retained_results"
    if _has_blocking_overlay(app_els, height):
        return None, "overlay_or_ad"
    actual_q = _read_search_query(app_els)
    if actual_q != want_q:
        return None, "wrong_query"
    res_box = _results_container(app_els, width, height)
    if res_box is not None and _has_results_ad(app_els, res_box.bounds):
        return None, "overlay_or_ad"

    allowed_ids = resolve_authorized_identities(worker, identities)
    if not allowed_ids:
        return None, "no_authorized_target"
    stale = stale_fingerprints or set()
    sp_boxes = _sponsored_boxes(app_els)

    saw_stale = False
    saw_protected = False

    # Priority 1: Authorized channel result via production matcher.
    channel_hits = worker._channel_result_matches(app_els, allowed_ids, filtered=filtered)
    for handle, el in channel_hits:
        if not (el.enabled and el.clickable and is_safe_warmup_target(el)):
            continue
        if _inside_boxes(el, sp_boxes):
            continue
        safe_el = _safe_channel_row_target(el, app_els)
        if safe_el is None:
            saw_protected = True
            continue
        if _inside_boxes(safe_el, sp_boxes):
            continue
        if element_fingerprint(el) in stale or element_fingerprint(safe_el) in stale:
            saw_stale = True
            continue
        return (
            GuardedRouteTarget(
                kind="channel",
                element=safe_el,
                handle=handle,
                title=allowed_ids[handle],
                query=want_q,
            ),
            "ok",
        )

    # Priority 2: Clickable Shorts shelf tile carrying an exact authorized creator identity.
    y_min = res_box.bounds[1] if res_box is not None else int(height * 0.15)
    y_max = res_box.bounds[3] if res_box is not None else int(height * 0.86)
    shelf_candidates: list[Element] = []
    for e in app_els:
        if not (e.enabled and e.clickable and is_safe_warmup_target(e)):
            continue
        if not (y_min <= e.bounds[1] and e.bounds[3] <= y_max and e.area >= width * height * 0.015):
            continue
        if _inside_boxes(e, sp_boxes):
            continue
        low = _norm(f"{e.text} {e.desc}")
        is_short_tile = e.resource_id.endswith((":id/reel_item", ":id/reel_item_container")) or low.endswith(
            _SHORTS_SHELF_SUFFIXES
        )
        if not is_short_tile:
            continue
        shelf_candidates.append(e)
    shelf_candidates.sort(key=lambda e: (e.bounds[1], e.bounds[0]))

    for el in shelf_candidates:
        if _is_protected_control(el) or _element_overlaps_protected(el, app_els):
            saw_protected = True
            continue
        handle = _match_authorized_shorts_shelf_handle(f"{el.text} {el.desc}", allowed_ids)
        if handle is None:
            continue
        if element_fingerprint(el) in stale:
            saw_stale = True
            continue
        return (
            GuardedRouteTarget(
                kind="shorts_shelf",
                element=el,
                handle=handle,
                title=allowed_ids[handle],
                query=want_q,
            ),
            "ok",
        )

    if saw_protected:
        return None, "protected_control"
    if saw_stale:
        return None, "stale_rows"
    return None, "no_authorized_target"


def find_authorized_retained_target(
    worker: YouTubeWarmup,
    elements: list[Element],
    *,
    expected_query: str,
    identities: dict[str, str] | None = None,
    filtered: bool = False,
    stale_fingerprints: set[tuple[str, tuple[int, int, int, int]]] | None = None,
) -> GuardedRouteTarget | None:
    """Select an exact visible, clickable, authorized channel or Shorts shelf target on retained results."""
    resolved = resolve_authorized_identities(worker, identities)
    target, _ = _find_retained_target_with_reason(
        worker,
        elements,
        expected_query=expected_query,
        identities=resolved,
        filtered=filtered,
        stale_fingerprints=stale_fingerprints,
    )
    return target


def _verify_exact_channel_handle(worker: YouTubeWarmup, expected_handle: str, title: str) -> str | None:
    """Verify exact channel @handle identity (never allowing title-only bypass)."""
    actual = worker._verify_seed_channel(expected_handle, title)
    if actual != expected_handle:
        return None
    height = worker.screen.size()[1]
    page = filter_app_elements(worker.screen.elements())
    profile_tabs = [
        e
        for e in page
        if height * 0.08 <= e.bounds[1] <= height * 0.75
        and any(e.says(tab) for tab in ("Home", "Videos", "Shorts", "Live", "Playlists"))
    ]
    if not profile_tabs:
        return None
    header_bottom = min(e.bounds[1] for e in profile_tabs)

    def read_handles(els: list[Element]) -> list[tuple[int, str]] | None:
        header = [e for e in (*page, *els) if e.bounds[1] < header_bottom]
        found: list[tuple[int, str]] = []
        seen_h: set[str] = set()
        for e in sorted(header, key=lambda x: (x.bounds[1], x.bounds[0])):
            for h in _youtube_header_handles([e], height):
                nh = norm_handle_strict(h)
                if nh and nh not in seen_h:
                    seen_h.add(nh)
                    found.append((e.bounds[1], nh))
        return found or None

    found_handles, _, _ = worker._with_optional_ocr(read_handles)
    if not found_handles:
        return None
    # Primary channel @handle is the top-most header handle (allowing bio/sister @mentions below it,
    # while still failing closed if the primary handle belongs to a different channel).
    primary = found_handles[0][1]
    return primary if handles_equal(primary, expected_handle) else None


def _in_youtube_user(worker: YouTubeWarmup) -> bool:
    """True only when foreground package is YouTube AND (if int user is reported) matches spec.user."""
    fore = worker.phone.fore_app()
    if not fore or fore[0] != YOUTUBE:
        return False
    expected_user = getattr(getattr(worker, "spec", None), "user", None)
    if (
        len(fore) >= 2
        and isinstance(fore[1], int)
        and not isinstance(fore[1], bool)
        and expected_user is not None
        and fore[1] != int(expected_user)
    ):
        return False
    return True


def _verify_shorts_player_post_state(
    worker: YouTubeWarmup,
    expected_handle: str,
    expected_title: str,
) -> bool:
    """Confirm real YouTube Shorts playback with exact authorized creator and non-ad caption."""
    if worker.phone.fore_app()[0] != YOUTUBE:
        return False
    cur = worker._wait_shorts_ready(filter_app_elements(worker.screen.elements()))
    _, height = worker.screen.size()
    if _has_blocking_overlay(cur, height) or not worker._seed_playing(cur, shorts=True):
        return False
    creator, caption = worker._extract_shorts_meta_with_ocr(cur)
    combined = _norm(f"{creator} {caption}")
    if not creator or not caption or _LITHO_AD_RE.search(combined):
        return False
    return worker._matches_seed_creator(expected_handle, expected_title, creator, cur)


def recover_from_blank_shorts_grid(
    worker: YouTubeWarmup,
    *,
    expected_query: str,
    identities: dict[str, str] | None = None,
    verify_player: bool = False,
    allow_channel_refilter: bool = True,
    stale_fingerprints: set[tuple[str, tuple[int, int, int, int]]] | None = None,
    max_back_steps: int = 2,
    provenance: str = "runtime",
) -> GuardedRecoveryResult:
    """Back out of a blank Litho Shorts grid and route via an unmodified GuardedScreen.

    Never taps blank coordinates, never spends an extra search, and never grants
    identity, player, or search credit without verified post-state.
    """
    if not _in_youtube_user(worker):
        return GuardedRecoveryResult(ok=False, reason="unrelated_app", provenance=provenance)

    width, height = worker.screen.size()
    raw = worker.screen.elements()
    worker.driver.check_environment(raw)
    if getattr(worker.driver, "recovered_focus", False):
        raw = worker.screen.elements()
    app_els = filter_app_elements(raw)

    want_q = _norm(expected_query)
    if not want_q or _read_search_query(app_els) != want_q:
        return GuardedRecoveryResult(ok=False, reason="wrong_query", provenance=provenance)
    if _has_blocking_overlay(app_els, height):
        return GuardedRecoveryResult(ok=False, reason="overlay_or_ad", provenance=provenance)
    res_box = _results_container(app_els, width, height)
    if res_box is not None and _has_results_ad(app_els, res_box.bounds):
        return GuardedRecoveryResult(ok=False, reason="overlay_or_ad", provenance=provenance)
    if not is_blank_litho_shorts_grid(app_els, (width, height), expected_query=want_q):
        return GuardedRecoveryResult(ok=False, reason="not_blank_grid", provenance=provenance)

    # Step 1: Back out of the blank filtered grid without tapping blank coordinates.
    backed_out = False
    raw_retained = raw
    retained_els = app_els
    for _ in range(max(1, max_back_steps)):
        worker.screen.press_back()
        worker.driver.sleep(1.0)
        if not _in_youtube_user(worker):
            return GuardedRecoveryResult(ok=False, reason="unrelated_app", backed_out=False, provenance=provenance)
        raw_retained = worker.screen.elements()
        worker.driver.check_environment(raw_retained)
        if getattr(worker.driver, "recovered_focus", False):
            raw_retained = worker.screen.elements()
        retained_els = filter_app_elements(raw_retained)
        if not is_blank_litho_shorts_grid(retained_els, (width, height), expected_query=want_q):
            backed_out = True
            break

    if not backed_out:
        return GuardedRecoveryResult(ok=False, reason="no_retained_results", backed_out=False, provenance=provenance)
    if _has_blocking_overlay(retained_els, height):
        return GuardedRecoveryResult(ok=False, reason="overlay_or_ad", backed_out=True, provenance=provenance)
    if _read_search_query(retained_els) != want_q:
        return GuardedRecoveryResult(ok=False, reason="wrong_query", backed_out=True, provenance=provenance)

    resolved_ids = resolve_authorized_identities(worker, identities)
    target, reason = _find_retained_target_with_reason(
        worker,
        retained_els,
        expected_query=want_q,
        identities=resolved_ids,
        filtered=False,
        stale_fingerprints=stale_fingerprints,
    )
    if target is None and reason == "no_authorized_target":
        # Also allow already-channel-filtered retained rows (e.g. Subscribe + View Channel).
        target, reason = _find_retained_target_with_reason(
            worker,
            retained_els,
            expected_query=want_q,
            identities=resolved_ids,
            filtered=True,
            stale_fingerprints=stale_fingerprints,
        )
    if target is None and allow_channel_refilter and reason == "no_authorized_target":
        if worker._open_channel_filter(raw_retained, height, label="Channels"):
            if not _in_youtube_user(worker):
                return GuardedRecoveryResult(ok=False, reason="unrelated_app", backed_out=True, provenance=provenance)
            raw_retained = worker.screen.elements()
            worker.driver.check_environment(raw_retained)
            if getattr(worker.driver, "recovered_focus", False):
                raw_retained = worker.screen.elements()
            retained_els = filter_app_elements(raw_retained)
            target, reason = _find_retained_target_with_reason(
                worker,
                retained_els,
                expected_query=want_q,
                identities=resolved_ids,
                filtered=True,
                stale_fingerprints=stale_fingerprints,
            )

    if target is None:
        return GuardedRecoveryResult(ok=False, reason=reason, backed_out=True, provenance=provenance)

    # Step 2: Tap the exact visible clickable authorized target through GuardedScreen.
    if not worker.driver.safe_tap(target.element):
        return GuardedRecoveryResult(ok=False, reason="tap_failed", backed_out=True, provenance=provenance)
    worker.driver.sleep(1.5)
    if not _in_youtube_user(worker):
        return GuardedRecoveryResult(
            ok=False, reason="unrelated_app", backed_out=True, target_tapped=True, provenance=provenance
        )

    # Step 3: Verify real post-state before granting any identity, player, or search credit.
    if target.kind == "shorts_shelf":
        if _verify_shorts_player_post_state(worker, target.handle, target.title):
            return GuardedRecoveryResult(
                ok=True,
                reason="shorts_player_verified",
                route_kind="shorts_shelf",
                backed_out=True,
                verified_handle=target.handle,
                target_tapped=True,
                player_verified=True,
                search_credit=True,
                playable_tiles=1,
                provenance=provenance,
            )
        return GuardedRecoveryResult(
            ok=False,
            reason="no_verified_player",
            route_kind="shorts_shelf",
            backed_out=True,
            verified_handle="",
            target_tapped=True,
            player_verified=False,
            search_credit=False,
            playable_tiles=0,
            provenance=provenance,
        )

    raw_post = worker.screen.elements()
    worker.driver.check_environment(raw_post)
    if getattr(worker.driver, "recovered_focus", False):
        raw_post = worker.screen.elements()
    post_page = filter_app_elements(raw_post)
    if _has_blocking_overlay(post_page, height) or worker._is_server_error_screen(post_page):
        return GuardedRecoveryResult(
            ok=False,
            reason="overlay_or_ad",
            route_kind="channel_shorts_tab",
            backed_out=True,
            target_tapped=True,
            provenance=provenance,
        )

    verified_handle = _verify_exact_channel_handle(worker, target.handle, target.title)
    if verified_handle is None:
        return GuardedRecoveryResult(
            ok=False,
            reason="missing_identity",
            route_kind="channel_shorts_tab",
            backed_out=True,
            verified_handle="",
            target_tapped=True,
            player_verified=False,
            search_credit=False,
            provenance=provenance,
        )

    # Refresh post_page after identity verification so tab lookup never acts on stale pre-OCR elements.
    raw_post = worker.screen.elements()
    worker.driver.check_environment(raw_post)
    if getattr(worker.driver, "recovered_focus", False):
        raw_post = worker.screen.elements()
    post_page = filter_app_elements(raw_post)

    shorts_tab = next(
        (
            e
            for e in post_page
            if e.enabled
            and e.clickable
            and height * 0.08 <= e.bounds[1] <= height * 0.72
            and e.says("Shorts")
            and not _is_protected_control(e)
        ),
        None,
    )
    if shorts_tab is None:
        return GuardedRecoveryResult(
            ok=False,
            reason="no_playable_shorts",
            route_kind="channel_shorts_tab",
            backed_out=True,
            verified_handle=verified_handle,
            target_tapped=True,
            provenance=provenance,
        )
    if not shorts_tab.selected:
        if not worker.driver.safe_tap(shorts_tab):
            return GuardedRecoveryResult(
                ok=False,
                reason="no_playable_shorts",
                route_kind="channel_shorts_tab",
                backed_out=True,
                verified_handle=verified_handle,
                target_tapped=True,
                provenance=provenance,
            )
        worker.driver.sleep(1.2)
        if not _in_youtube_user(worker):
            return GuardedRecoveryResult(
                ok=False,
                reason="unrelated_app",
                route_kind="channel_shorts_tab",
                backed_out=True,
                verified_handle=verified_handle,
                target_tapped=True,
                provenance=provenance,
            )
        raw_post = worker.screen.elements()
        worker.driver.check_environment(raw_post)
        if getattr(worker.driver, "recovered_focus", False):
            raw_post = worker.screen.elements()
        post_page = filter_app_elements(raw_post)
        selected_shorts = any(
            e.enabled
            and e.selected
            and height * 0.08 <= e.bounds[1] <= height * 0.72
            and e.says("Shorts")
            for e in post_page
        )
        if not selected_shorts:
            return GuardedRecoveryResult(
                ok=False,
                reason="no_playable_shorts",
                route_kind="channel_shorts_tab",
                backed_out=True,
                verified_handle=verified_handle,
                target_tapped=True,
                provenance=provenance,
            )

    tab_bottom = max(
        (
            e.bounds[3]
            for e in post_page
            if height * 0.08 <= e.bounds[1] <= height * 0.72
            and (e.bounds[3] - e.bounds[1]) <= 220
            and any(e.says(tab) for tab in ("Shorts", "Videos", "Home"))
        ),
        default=shorts_tab.bounds[3],
    )
    stale = stale_fingerprints or set()
    tiles = [
        t
        for t in worker._channel_shorts_tiles(post_page, width, height, max(height * 0.16, tab_bottom))
        if not _is_protected_control(t)
        and not _element_overlaps_protected(t, post_page)
        and element_fingerprint(t) not in stale
    ]
    if not tiles:
        return GuardedRecoveryResult(
            ok=False,
            reason="no_playable_shorts",
            route_kind="channel_shorts_tab",
            backed_out=True,
            verified_handle=verified_handle,
            target_tapped=True,
            provenance=provenance,
        )

    if not verify_player:
        return GuardedRecoveryResult(
            ok=True,
            reason="channel_shorts_ready",
            route_kind="channel_shorts_tab",
            backed_out=True,
            verified_handle=verified_handle,
            target_tapped=True,
            player_verified=False,
            search_credit=False,
            playable_tiles=len(tiles),
            provenance=provenance,
        )

    if not worker.driver.safe_tap(tiles[0]):
        return GuardedRecoveryResult(
            ok=False,
            reason="no_verified_player",
            route_kind="channel_shorts_tab",
            backed_out=True,
            verified_handle=verified_handle,
            target_tapped=True,
            playable_tiles=len(tiles),
            provenance=provenance,
        )
    worker.driver.sleep(1.5)
    if _verify_shorts_player_post_state(worker, verified_handle, target.title):
        return GuardedRecoveryResult(
            ok=True,
            reason="shorts_player_verified",
            route_kind="channel_shorts_tab",
            backed_out=True,
            verified_handle=verified_handle,
            target_tapped=True,
            player_verified=True,
            search_credit=True,
            playable_tiles=len(tiles),
            provenance=provenance,
        )
    return GuardedRecoveryResult(
        ok=False,
        reason="no_verified_player",
        route_kind="channel_shorts_tab",
        backed_out=True,
        verified_handle=verified_handle,
        target_tapped=True,
        player_verified=False,
        search_credit=False,
        playable_tiles=len(tiles),
        provenance=provenance,
    )
