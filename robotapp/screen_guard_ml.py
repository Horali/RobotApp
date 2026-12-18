"""Specialist M2: Dual-Modality Screen-State, Popup & Guard-0 Safety Classifier (CPU ONNX).

Standalone local CPU runtime (`onnxruntime` + `numpy` + `PIL`, zero PyTorch/Transformers deps)
reusable by both Android `RobotApp` (`u2` / `VisionScreen` Element trees + BGR/RGB frames) and
Chameleon laptop browser workers (DOM dicts + browser screenshots).

Safety invariants (non-negotiable):
  1. Default OFF behind `ROBOTAPP_ML_SCREEN_GUARD=1`, with 100% deterministic fail-open fallback
     when disabled, when model files are missing, or on any runtime error.
  2. Additive fail-closed Guard-0 protection: catches missed visual/paraphrased CAPTCHAs,
     checkpoints, login walls, shades, and ANRs even when XML/OCR text is sparse or empty.
  3. Never overrides `HARD_DENY_WORDS` (post, share, upload, publish, discard, delete, remove,
     log out, sign out, buy, subscribe, pay, report, block), never taps a Guard-0 screen, and
     never solves CAPTCHAs.
  4. Suppresses a caption-word false CAPTCHA stop (e.g. "puzzle" or "verify" inside a creator
     caption/bio) ONLY when structural evidence confirms no modal/webview/challenge container AND
     M2a (and M2b whenever a visual frame is present or required) agree with high confidence.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

log = logging.getLogger("robotapp")

ENV_ENABLE_FLAG: str = "ROBOTAPP_ML_SCREEN_GUARD"
ENV_MODEL_DIR: str = "ROBOTAPP_ML_SCREEN_GUARD_DIR"
ENV_THREADS: str = "ROBOTAPP_ML_SCREEN_GUARD_THREADS"

# ---------------------------------------------------------------------------
# Canonical M2 Label Schemas (shared with training pipeline -> zero skew)
# ---------------------------------------------------------------------------

GUARD0_LABELS: tuple[str, ...] = (
    "safe",
    "captcha",
    "password",
    "2fa",
    "logged_out",
    "checkpoint",
)
GUARD0_LABEL_TO_ID: dict[str, int] = {lbl: idx for idx, lbl in enumerate(GUARD0_LABELS)}

SCREEN_STATE_LABELS: tuple[str, ...] = (
    "feed_home",
    "profile_channel",
    "search_explore",
    "camera_create",
    "gallery_picker",
    "video_editor",
    "publish_details",
    "upload_or_share_sheet",
    "popup_known_or_app",
    "popup_system_or_anr",
    "auth_or_login_wall",
    "captcha_or_checkpoint",
    "system_shade_or_launcher",
    "blank_or_loading",
)
SCREEN_STATE_LABEL_TO_ID: dict[str, int] = {lbl: idx for idx, lbl in enumerate(SCREEN_STATE_LABELS)}

POPUP_ACTION_LABELS: tuple[str, ...] = (
    "none",
    "safe_dismiss",
    "press_back",
    "stop_needs_human",
)
POPUP_ACTION_LABEL_TO_ID: dict[str, int] = {lbl: idx for idx, lbl in enumerate(POPUP_ACTION_LABELS)}

VISUAL_STATE_LABELS: tuple[str, ...] = (
    "normal_app_ui",
    "captcha_slider_or_grid",
    "checkpoint_or_login_wall",
    "system_anr_or_shade",
    "blank_or_loading",
)
VISUAL_STATE_LABEL_TO_ID: dict[str, int] = {lbl: idx for idx, lbl in enumerate(VISUAL_STATE_LABELS)}

# Standalone copy of HARD_DENY_WORDS & DENY_WORDS (kept in sync with robotapp.popups via tests).
HARD_DENY_WORDS: tuple[str, ...] = (
    "post",
    "share",
    "upload",
    "publish",
    "discard",
    "delete",
    "remove",
    "log out",
    "sign out",
    "buy",
    "subscribe",
    "pay",
    "report",
    "block",
)
DENY_WORDS: tuple[str, ...] = HARD_DENY_WORDS + (
    "allow",
    "next",
    "send",
    "confirm",
    "install",
    "update",
    "yes",
)

SAFE_CONTENT_STATES: frozenset[str] = frozenset(
    {
        "feed_home",
        "profile_channel",
        "search_explore",
    }
)
GUARD0_HAZARD_LABELS: frozenset[str] = frozenset(
    {
        "captcha",
        "password",
        "2fa",
        "logged_out",
        "checkpoint",
    }
)
VISUAL_HAZARD_LABELS: frozenset[str] = frozenset(
    {
        "captcha_slider_or_grid",
        "checkpoint_or_login_wall",
    }
)

# Structural markers (mirroring recovery.py / popups.py plus browser DOM roles).
_MODAL_MARKERS: tuple[str, ...] = (
    "android:id/alerttitle",
    "android:id/parentpanel",
    "android:id/message",
    "android:id/contentpanel",
    "android:id/buttonpanel",
    "android:id/aerr_",
    ":id/dialog",
    ":id/alert_title",
    ":id/alert_dialog",
    ":id/captcha",
    ":id/verify",
    "webview",
    "challenge",
    "checkpoint",
    "recaptcha",
    "hcaptcha",
    "turnstile",
    "arkose",
    "funcaptcha",
)
_USER_CONTENT_ID_SUFFIXES: tuple[str, ...] = (
    ":id/ptm",
    ":id/psc",
    ":id/clips_caption_text",
    ":id/clips_caption_component",
    ":id/clips_caption_text_view",
    ":id/caption_text_view",
    ":id/clips_author_username",
    ":id/bio",
    ":id/profile_bio",
    ":id/user_bio",
    ":id/comment_text",
    ":id/comment_content",
    ":id/video_title",
    ":id/reel_caption",
)
_EXACT_CAPTION_IDS: frozenset[str] = frozenset(
    {
        "com.zhiliaoapp.musically:id/desc",
        "com.ss.android.ugc.trill:id/desc",
        "com.instagram.android:id/row_feed_comment_textview_layout",
        "com.instagram.android:id/profile_header_bio_text",
        "com.google.android.youtube:id/reel_player_title",
    }
)
_ACTIVE_PLAYER_ID_SUFFIXES: tuple[str, ...] = (
    ":id/reel_player_page_container",
    ":id/clips_video_container",
    ":id/clips_viewer_view_pager",
    ":id/view_pager",
    "com.zhiliaoapp.musically:id/long_press_layout",
    "com.zhiliaoapp.musically:id/player_view",
    "com.zhiliaoapp.musically:id/video_seek_bar",
    "com.ss.android.ugc.trill:id/long_press_layout",
    "com.ss.android.ugc.trill:id/player_view",
    "com.ss.android.ugc.trill:id/video_seek_bar",
    "com.google.android.youtube:id/reel_recycler",
    "com.google.android.youtube:id/reel_watch_player",
)
_SYSTEM_DIALOG_MARKERS: tuple[str, ...] = (
    "android:id/aerr_",
    "com.android.permissioncontroller:",
    "com.google.android.permissioncontroller:",
    "com.android.packageinstaller:",
    "com.hoffnung:",
    "com.transsion.",
    "permission_deny_button",
    "permission_allow_button",
    "aerr_wait",
    "aerr_close",
)
_SYSTEM_NAV_DESCS: frozenset[str] = frozenset({"overview", "recents", "recent apps"})
_AMBIENT_SYSTEMUI_LABELS: frozenset[str] = frozenset(
    {
        "overview",
        "recents",
        "recent apps",
        "back",
        "home",
        "switch input method",
        "vpn on.",
        "vpn on",
        "ringer silent.",
        "ringer silent",
        "wifi signal full.",
        "wifi signal full",
        "k/s",
        "m/s",
        "b/s",
        "kb/s",
        "mb/s",
    }
)
_AMBIENT_STATUS_RE = re.compile(
    r"^(?:\d{1,2}:\d{2}(?:\s*[ap]m)?|\d+(?:\.\d+)?\s*(?:%|k/s|m/s|b/s|kb/s|mb/s)?|\d+\s*bars?|wifi\s+.+|mobile\s+data.+|battery\s+\d+%?)$",
    re.I,
)
_AMBIENT_RIDS: frozenset[str] = frozenset(
    {
        "navigation_bar_frame",
        "navigation_bar_view",
        "navigation_inflater",
        "nav_buttons",
        "ends_group",
        "center_group",
        "recent_apps",
        "status_bar_launch_animation_container",
        "status_bar_container",
        "status_bar",
        "status_bar_contents",
        "status_bar_left_side",
        "notification_icon_area",
        "notification_icon_area_inner",
        "notificationicons",
        "cutout_space_view",
        "system_icon_area",
        "system_icons",
        "statusicons",
        "wifi_combo",
        "network_rate_view",
        "network_rate_unit_view",
        "clock",
        "battery",
        "vpn",
        "content",
        "action_bar_root",
        "decor_content_parent",
    }
)
_EDIT_FIELD_MARKERS: tuple[str, ...] = (
    "edit_text",
    "edittext",
    "search_src_text",
    "search_edit",
    "tv_search",
    "caption_input",
    "caption_field",
    "password_input",
    "password",
    "url_bar",
    "textbox",
    "searchbox",
    "input",
)
_WEBVIEW_MARKERS: tuple[str, ...] = (
    "webview",
    "custom_tabs",
    "url_bar",
    "com.android.chrome",
    "iframe",
    "captcha_webview",
    "challenge_webview",
)
_NAV_TAB_LABELS: frozenset[str] = frozenset(
    {
        "for you",
        "following",
        "home",
        "shorts",
        "reels",
        "inbox",
        "profile",
        "you",
        "subscriptions",
        "friends",
        "search and explore",
    }
)
_NAV_TAB_RID_MARKERS: tuple[str, ...] = (
    "tab_fyp",
    "tab_fol",
    "nav_home",
    "nav_profile",
    "nav_inbox",
    "nav_friends",
    "feed_tab",
    "profile_tab",
    "clips_tab",
    "search_tab",
    "tab_home",
    "tab_shorts",
    "tab_you",
    "tab_subs",
)
_SAFE_DISMISS_LABELS: frozenset[str] = frozenset(
    {
        "not now",
        "skip",
        "no thanks",
        "no, thanks",
        "maybe later",
        "later",
        "cancel",
        "got it",
        "dismiss",
        "dismiss update dialog",
        "close",
        "close draft picker",
        "close minimized player",
        "x",
        "ok",
        "don't allow",
        "denied",
        "deny",
        "wait",
        "close app",
        "while using the app",
        "start new video",
        "start new",
        "save draft",
        "savedraft",
        "agree and continue",
        "i agree",
    }
)

_HARD_DENY_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(w) for w in sorted(HARD_DENY_WORDS, key=len, reverse=True)) + r")\b",
    re.I,
)
_DENY_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(w) for w in sorted(DENY_WORDS, key=len, reverse=True)) + r")\b",
    re.I,
)

# ---------------------------------------------------------------------------
# PII & Secret Scrubbing (used during harvesting AND before saving logs)
# ---------------------------------------------------------------------------

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_SECRET_TOKEN_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_\-]{16,}|gh[opsu]_[A-Za-z0-9]{20,}|hf_[A-Za-z0-9]{16,}|AIza[0-9A-Za-z\-_]{25,}|ya29\.[0-9A-Za-z\-_]{20,})\b"
)
_LONG_HEX_RE = re.compile(r"\b[0-9a-fA-F]{32,}\b")
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{2,5})?\b")
_PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d\s\-().]{7,16}\d)(?!\w)")
_WIN_USER_PATH_RE = re.compile(r"[A-Za-z]:\\Users\\[^\\\s\"']+", re.I)
_UNIX_USER_PATH_RE = re.compile(r"/(?:home|Users)/[^/\s\"']+")
_BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{12,}", re.I)


def scrub_pii_text(text: str) -> str:
    """Redact emails, phone numbers, IPs, tokens, and user paths while preserving UI keywords."""
    if not text:
        return ""
    s = str(text)
    s = _SECRET_TOKEN_RE.sub("<TOKEN>", s)
    s = _BEARER_RE.sub("Bearer <TOKEN>", s)
    s = _EMAIL_RE.sub("<EMAIL>", s)
    s = _WIN_USER_PATH_RE.sub("<USER_PATH>", s)
    s = _UNIX_USER_PATH_RE.sub("<USER_PATH>", s)
    s = _IPV4_RE.sub("<IP>", s)
    s = _LONG_HEX_RE.sub("<HEX>", s)
    # Only scrub phone-like runs that aren't video timestamps (00:15) or counters (1,234)
    def _phone_sub(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = re.sub(r"\D", "", raw)
        if len(digits) >= 9:
            return "<PHONE>"
        return raw

    s = _PHONE_RE.sub(_phone_sub, s)
    return " ".join(s.replace("\u2019", "'").replace("\u2018", "'").split())


def is_hard_denied_button(label: str) -> bool:
    """True if tapping this label violates the non-negotiable HARD_DENY_WORDS boundary."""
    norm = " ".join((label or "").strip().lower().replace("\u2019", "'").split())
    if not norm:
        return False
    return norm in HARD_DENY_WORDS or bool(_HARD_DENY_RE.search(norm))


def is_denied_button(label: str) -> bool:
    """True if tapping this label hits DENY_WORDS (publishing, destructive, or affirmative risks)."""
    norm = " ".join((label or "").strip().lower().replace("\u2019", "'").split())
    if not norm:
        return False
    return norm in DENY_WORDS or bool(_DENY_RE.search(norm))


# ---------------------------------------------------------------------------
# Compact Dual-Modality UI-Tree & Browser DOM Serializer
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StructuralFeatures:
    """Deterministic structural facts extracted alongside serialized text for safety fusion."""

    source: str  # "u2" | "vision" | "dom" | "text"
    platform: str
    focused_window: str
    dom_url: str
    element_count: int
    modal_container: bool
    active_player: bool
    system_dialog: bool
    vision_ocr_only: bool
    has_hard_deny_button: bool
    caption_node_count: int
    ui_node_count: int
    modal_text: str
    ui_text: str
    button_text: str
    content_text: str
    system_text: str
    n_click: int = 0
    n_edit: int = 0
    has_dialog: bool = False
    has_webview: bool = False
    has_nav_tabs: bool = False
    has_popup_dismiss: bool = False
    top_rids: str = ""
    foreground_pkg: str = ""


def _effective_package(package: str, resource_id: str) -> str:
    pkg = (package or "").strip()
    if pkg:
        return pkg
    rid = (resource_id or "").strip()
    if ":id/" in rid:
        return rid.split(":id/", 1)[0].strip()
    return ""


def _norm_label(raw: str) -> str:
    return " ".join((raw or "").strip().replace("\u2019", "'").replace("\u2018", "'").split())


def _is_system_nav_like(resource_id: str, package: str, text: str, desc: str) -> bool:
    rid = (resource_id or "").lower()
    pkg = _effective_package(package, resource_id).lower()
    if pkg == "com.android.systemui" or rid.startswith("com.android.systemui:"):
        return True
    if not (text or "").strip() and (desc or "").strip().lower() in _SYSTEM_NAV_DESCS:
        return True
    joined = f"{text} {desc}".strip().lower()
    if " notification:" in joined or joined.endswith(" notification:"):
        return True
    return False


def _short_rid(resource_id: str) -> str:
    rid = (resource_id or "").strip()
    if not rid:
        return ""
    if ":id/" in rid:
        rid = rid.split(":id/", 1)[1]
    elif "/" in rid:
        rid = rid.rsplit("/", 1)[-1]
    rid = re.sub(r"[^A-Za-z0-9_:\-]", "", rid)[:32]
    return rid


def _y_band(bounds: tuple[int, int, int, int], screen_h: int) -> str:
    if screen_h <= 0 or bounds == (0, 0, 0, 0):
        return ""
    cy = (bounds[1] + bounds[3]) * 0.5 / float(screen_h)
    if cy < 0.22:
        return "top"
    if cy > 0.80:
        return "bot"
    return "mid"


def _infer_platform_from_packages(packages: Sequence[str], fallback: str = "") -> str:
    if fallback:
        return fallback.strip().lower()
    joined = " ".join(packages).lower()
    if "musically" in joined or "ugc.trill" in joined or "tiktok" in joined:
        return "tiktok"
    if "instagram" in joined:
        return "instagram"
    if "youtube" in joined:
        return "youtube"
    if "vending" in joined or "google.android.gms" in joined:
        return "play"
    if "singbox" in joined or "nekoray" in joined or "sfa" in joined:
        return "vpn"
    if "permissioncontroller" in joined or "hoffnung" in joined or "xoslauncher" in joined:
        return "android"
    return "unknown"


def _dedupe_join(items: Sequence[str], *, max_items: int, max_chars: int) -> str:
    seen_low: set[str] = set()
    kept: list[str] = []
    total = 0
    for raw in items:
        s = _norm_label(raw)
        if not s:
            continue
        low = s.lower()
        if low in seen_low:
            continue
        seen_low.add(low)
        if len(kept) >= max_items:
            break
        if total + len(s) + 3 > max_chars and kept:
            break
        kept.append(s)
        total += len(s) + 3
    return " | ".join(kept)[:max_chars]


def serialize_elements(
    elements: Sequence[Any],
    *,
    platform: str = "",
    focused_window: str = "",
    scrub_pii: bool = True,
    max_chars: int = 1200,
) -> tuple[str, StructuralFeatures]:
    """Serialize Android `Element` list into compact structural-header + role-tagged text."""
    elems = list(elements or ())
    packages: list[str] = []
    max_y = 0
    modal_container = False
    active_player = False
    system_dialog = False
    has_hard_deny = False
    has_webview = False
    has_nav_tabs = False
    has_popup_dismiss = False
    n_click = 0
    n_edit = 0
    vision_nodes = 0
    non_vision_nodes = 0

    modal_items: list[str] = []
    btn_items: list[str] = []
    ui_items: list[str] = []
    content_items: list[str] = []
    sys_items: list[str] = []
    sem_rid_hints: list[str] = []
    short_rid_hints: list[str] = []

    for e in elems:
        bounds = getattr(e, "bounds", (0, 0, 0, 0)) or (0, 0, 0, 0)
        if len(bounds) == 4 and bounds[3] > max_y:
            max_y = int(bounds[3])
        rid_pre = str(getattr(e, "resource_id", "") or "")
        pkg_pre = _effective_package(str(getattr(e, "package", "") or ""), rid_pre)
        if pkg_pre:
            packages.append(pkg_pre)
    screen_h = max_y if max_y >= 400 else 2400
    status_bar_y = max(120, int(screen_h * 0.055))
    nav_bar_y = int(screen_h * 0.93)

    # Determine whether a foreground app (non-SystemUI) owns the screen, even when `e.package == ""`
    # on legacy/frozen XML trees where package must be inferred from resource_id or mid-screen app nodes.
    non_sys_pkg_counts: dict[str, int] = {}
    for p in packages:
        if p != "com.android.systemui" and p != "android":
            non_sys_pkg_counts[p] = non_sys_pkg_counts.get(p, 0) + 1
    has_mid_non_sys_node = False
    for e in elems:
        rid_p = str(getattr(e, "resource_id", "") or "")
        pkg_p = _effective_package(str(getattr(e, "package", "") or ""), rid_p).lower()
        t_p = str(getattr(e, "text", "") or "")
        d_p = str(getattr(e, "desc", "") or "")
        b_p = getattr(e, "bounds", (0, 0, 0, 0)) or (0, 0, 0, 0)
        if pkg_p == "com.android.systemui" or rid_p.lower().startswith("com.android.systemui:"):
            continue
        if " notification:" in f"{t_p} {d_p}".lower():
            continue
        if len(b_p) == 4 and b_p != (0, 0, 0, 0):
            cy_p = (b_p[1] + b_p[3]) * 0.5
            if status_bar_y < cy_p < nav_bar_y and (t_p.strip() or d_p.strip() or rid_p):
                has_mid_non_sys_node = True
                break
        elif t_p.strip() or d_p.strip():
            has_mid_non_sys_node = True
            break
    has_foreground_app = bool(non_sys_pkg_counts) or has_mid_non_sys_node

    for e in elems:
        text = str(getattr(e, "text", "") or "")
        desc = str(getattr(e, "desc", "") or "")
        rid = str(getattr(e, "resource_id", "") or "")
        pkg = _effective_package(str(getattr(e, "package", "") or ""), rid)
        enabled = bool(getattr(e, "enabled", True))
        clickable = bool(getattr(e, "clickable", False))
        bounds = getattr(e, "bounds", (0, 0, 0, 0)) or (0, 0, 0, 0)

        rid_low = rid.lower()
        pkg_low = pkg.lower()
        if rid_low.startswith("vision:"):
            vision_nodes += 1
        elif rid or pkg:
            non_vision_nodes += 1

        if any(m in rid_low for m in _MODAL_MARKERS):
            modal_container = True
        if rid.endswith(_ACTIVE_PLAYER_ID_SUFFIXES):
            active_player = True
        if any(m in rid_low for m in _SYSTEM_DIALOG_MARKERS):
            system_dialog = True
        if any(m in rid_low or m in pkg_low for m in _WEBVIEW_MARKERS) or "web view" in f"{text} {desc}".lower():
            has_webview = True

        # Strip ambient status-bar / nav-bar chrome whenever a foreground app owns the screen,
        # while preserving genuine full SystemUI notification shades and QS panels.
        lbl_raw = _norm_label(text or desc)
        lbl_low = lbl_raw.lower()
        in_status_or_nav_strip = (
            len(bounds) == 4
            and bounds != (0, 0, 0, 0)
            and (bounds[3] <= status_bar_y or bounds[1] >= nav_bar_y)
        )
        is_sys_nav = _is_system_nav_like(rid, pkg, text, desc)
        if not is_sys_nav and has_foreground_app and in_status_or_nav_strip:
            if (
                not lbl_raw
                or lbl_low in _AMBIENT_SYSTEMUI_LABELS
                or bool(_AMBIENT_STATUS_RE.fullmatch(lbl_low))
            ):
                is_sys_nav = True

        if is_sys_nav:
            is_ambient_chrome = (
                not lbl_raw
                or lbl_low in _AMBIENT_SYSTEMUI_LABELS
                or bool(_AMBIENT_STATUS_RE.fullmatch(lbl_low))
                or (
                    has_foreground_app
                    and (
                        in_status_or_nav_strip
                        or " notification:" in lbl_low
                        or lbl_low.endswith(" notification:")
                    )
                )
            )
            if not is_ambient_chrome:
                sys_items.append(scrub_pii_text(lbl_raw) if scrub_pii else lbl_raw)
            continue

        # Combine text + distinct desc
        parts: list[str] = []
        t_clean = _norm_label(scrub_pii_text(text) if scrub_pii else text)
        d_clean = _norm_label(scrub_pii_text(desc) if scrub_pii else desc)
        if t_clean:
            parts.append(t_clean)
        if d_clean and d_clean.lower() != t_clean.lower():
            parts.append(d_clean)
        combined = " / ".join(parts)

        short_id = _short_rid(rid)
        short_low = short_id.lower()
        if short_id and short_low not in _AMBIENT_RIDS and short_low not in ("ocr", "split"):
            if len(short_id) >= 4:
                sem_rid_hints.append(short_id)
            elif len(short_id) >= 2 and pkg_low != "com.android.systemui":
                short_rid_hints.append(short_id)

        # Deterministic structural counters (n_edit, has_nav_tabs)
        if any(m in rid_low for m in _EDIT_FIELD_MARKERS) or any(
            k in lbl_low for k in ("add description", "write a caption", "caption your short", "enter your password", "search youtube", "phone number", "enter phone")
        ):
            n_edit += 1
        if any(m in rid_low for m in _NAV_TAB_RID_MARKERS) or (
            clickable and (t_clean.lower() in _NAV_TAB_LABELS or d_clean.lower() in _NAV_TAB_LABELS)
        ):
            has_nav_tabs = True

        if not combined:
            continue

        band = _y_band(bounds, screen_h)
        is_modal_node = any(m in rid_low for m in _MODAL_MARKERS)
        is_sys_node = any(m in rid_low for m in _SYSTEM_DIALOG_MARKERS)
        is_caption_node = (
            rid in _EXACT_CAPTION_IDS
            or rid.endswith(_USER_CONTENT_ID_SUFFIXES)
            or (rid_low == "vision:ocr" and active_player and not modal_container)
        )

        if clickable and enabled:
            n_click += 1
            t_low = t_clean.lower()
            d_low = d_clean.lower()
            if is_hard_denied_button(t_clean or d_clean):
                has_hard_deny = True
            elif (
                t_low in _SAFE_DISMISS_LABELS
                or d_low in _SAFE_DISMISS_LABELS
                or d_low.startswith(("close ", "dismiss "))
            ):
                has_popup_dismiss = True
            tag = f"{band}:{combined}" if band else combined
            if is_modal_node:
                modal_items.append(f"btn({tag})")
            elif is_sys_node:
                sys_items.append(f"btn({tag})")
            else:
                btn_items.append(tag)
        elif is_modal_node:
            modal_items.append(combined)
        elif is_sys_node:
            sys_items.append(combined)
        elif is_caption_node:
            content_items.append(combined[:180])
        else:
            ui_items.append(f"{band}:{combined[:140]}" if band else combined[:140])

    vision_ocr_only = vision_nodes > 0 and non_vision_nodes == 0
    src = "vision" if vision_ocr_only else "u2"
    plat = _infer_platform_from_packages(packages, fallback=platform)
    win_clean = scrub_pii_text(focused_window)[:80] if focused_window else ""
    if "challengeactivity" in win_clean.lower() or "checkpoint" in win_clean.lower():
        modal_container = True

    # Dominant foreground package (prefer real app package over android/systemui)
    main_pkg = ""
    if packages:
        pkg_counts: dict[str, int] = {}
        for p in packages:
            if p not in ("com.android.systemui", "android"):
                pkg_counts[p] = pkg_counts.get(p, 0) + 1
        if pkg_counts:
            main_pkg = max(pkg_counts.items(), key=lambda kv: kv[1])[0]
        else:
            non_sys = [p for p in packages if p != "com.android.systemui"]
            main_pkg = non_sys[0] if non_sys else packages[0]

    has_dialog = bool(modal_container or system_dialog)
    eff_player = bool(active_player and not modal_container)

    flags: list[str] = []
    if modal_container:
        flags.append("modal_container")
    if eff_player:
        flags.append("active_player")
    if system_dialog:
        flags.append("system_dialog")
    if vision_ocr_only:
        flags.append("vision_ocr")
    if not elems:
        flags.append("empty_tree")
    if has_hard_deny:
        flags.append("has_hard_deny_btn")

    modal_s = _dedupe_join(modal_items, max_items=10, max_chars=240)
    btn_s = _dedupe_join(btn_items, max_items=14, max_chars=240)
    ui_s = _dedupe_join(ui_items, max_items=14, max_chars=240)
    content_s = _dedupe_join(content_items, max_items=6, max_chars=180)
    sys_s = _dedupe_join(sys_items, max_items=8, max_chars=150)
    combined_rids = sem_rid_hints if len(sem_rid_hints) >= 3 else [*sem_rid_hints, *short_rid_hints]
    rid_s = _dedupe_join(combined_rids, max_items=6, max_chars=72)

    header = (
        f"[PLAT={plat}] [SRC={src}]"
        + (f" [PKG={main_pkg}]" if main_pkg else "")
        + (f" [WIN={win_clean}]" if win_clean else "")
        + f" [STRUCT n={len(elems)} click={n_click} edit={n_edit} dlg={int(has_dialog)} "
          f"web={int(has_webview)} plyr={int(eff_player)} nav={int(has_nav_tabs)} dism={int(has_popup_dismiss)}]"
        + (f" [FLAGS={','.join(flags)}]" if flags else "")
    )

    sections = [header]
    if rid_s:
        sections.append(f"[IDS] {rid_s}")
    if modal_s:
        sections.append(f"[MODAL] {modal_s}")
    if sys_s:
        sections.append(f"[SYS] {sys_s}")
    if btn_s:
        sections.append(f"[BTN] {btn_s}")
    if ui_s:
        sections.append(f"[UI] {ui_s}")
    if content_s:
        sections.append(f"[CONTENT] {content_s}")

    summary = "\n".join(sections)[:max_chars]
    feats = StructuralFeatures(
        source=src,
        platform=plat,
        focused_window=win_clean,
        dom_url="",
        element_count=len(elems),
        modal_container=modal_container,
        active_player=eff_player,
        system_dialog=system_dialog,
        vision_ocr_only=vision_ocr_only,
        has_hard_deny_button=has_hard_deny,
        caption_node_count=len(content_items),
        ui_node_count=len(ui_items) + len(btn_items),
        modal_text=modal_s,
        ui_text=ui_s,
        button_text=btn_s,
        content_text=content_s,
        system_text=sys_s,
        n_click=n_click,
        n_edit=n_edit,
        has_dialog=has_dialog,
        has_webview=has_webview,
        has_nav_tabs=has_nav_tabs,
        has_popup_dismiss=has_popup_dismiss,
        top_rids=rid_s,
        foreground_pkg=main_pkg,
    )
    return summary, feats


def serialize_dom(
    dom: Mapping[str, Any],
    *,
    platform: str = "",
    scrub_pii: bool = True,
    max_chars: int = 1200,
) -> tuple[str, StructuralFeatures]:
    """Serialize a browser DOM text dict (Chameleon laptop worker) into the shared M2a format."""
    url_raw = str(dom.get("url") or "")
    url_clean = scrub_pii_text(url_raw).split("?", 1)[0][:120]
    title_raw = str(dom.get("title") or "")
    title_clean = scrub_pii_text(title_raw)[:100] if scrub_pii else _norm_label(title_raw)[:100]

    plat = (platform or str(dom.get("platform") or "")).strip().lower()
    if not plat:
        url_low = url_clean.lower()
        if "tiktok.com" in url_low:
            plat = "tiktok"
        elif "instagram.com" in url_low:
            plat = "instagram"
        elif "youtube.com" in url_low or "youtu.be" in url_low:
            plat = "youtube"
        else:
            plat = "web"

    modal_items: list[str] = []
    btn_items: list[str] = []
    ui_items: list[str] = []
    content_items: list[str] = []
    sys_items: list[str] = []

    modal_container = bool(dom.get("has_modal") or dom.get("has_captcha_iframe"))
    active_player = bool(dom.get("active_player") or dom.get("is_video_feed"))
    has_hard_deny = False

    url_low = url_clean.lower()
    if any(tok in url_low for tok in ("/challenge", "/checkpoint", "/captcha", "/verify", "arkose", "recaptcha")):
        modal_container = True

    def _clean(v: Any) -> str:
        s = str(v or "")
        return _norm_label(scrub_pii_text(s) if scrub_pii else s)

    # Flat shorthand fields for simple Chameleon DOM payloads
    for key, bucket in (
        ("modal_text", modal_items),
        ("dialog_text", modal_items),
        ("iframe_text", modal_items),
        ("caption_text", content_items),
        ("bio_text", content_items),
        ("comment_text", content_items),
        ("body_text", ui_items),
    ):
        val = dom.get(key)
        if isinstance(val, str) and val.strip():
            bucket.append(_clean(val)[:200])
            if key in ("modal_text", "dialog_text", "iframe_text"):
                modal_container = True
        elif isinstance(val, (list, tuple)):
            for item in val:
                c = _clean(item)
                if c:
                    bucket.append(c[:200])
                    if key in ("modal_text", "dialog_text", "iframe_text"):
                        modal_container = True

    n_click = 0
    n_edit = 0
    has_webview = bool(dom.get("has_captcha_iframe"))
    has_nav_tabs = False
    has_popup_dismiss = False

    for b in dom.get("buttons") or ():
        c = _clean(b)
        if c:
            n_click += 1
            if is_hard_denied_button(c):
                has_hard_deny = True
            elif c.lower() in _SAFE_DISMISS_LABELS:
                has_popup_dismiss = True
            btn_items.append(c)

    nodes = dom.get("nodes") or ()
    for node in nodes:
        if not isinstance(node, Mapping):
            continue
        text = _clean(node.get("text") or node.get("aria_label") or node.get("label") or "")
        if not text:
            continue
        role = str(node.get("role") or node.get("tag") or "").lower()
        tag_name = str(node.get("tag") or "").lower()
        container = str(node.get("container") or "").lower()
        in_iframe = bool(node.get("in_iframe", False))
        clickable = bool(node.get("clickable", role in ("button", "a", "link", "submit")))
        node_id = str(node.get("id") or node.get("class") or "").lower()

        if in_iframe:
            has_webview = True
        if role in ("textbox", "searchbox", "input") or tag_name in ("input", "textarea"):
            n_edit += 1
        if tag_name == "nav" or text.lower() in _NAV_TAB_LABELS:
            has_nav_tabs = True

        is_modal = (
            in_iframe
            or container in ("modal", "dialog", "alertdialog", "captcha", "challenge", "overlay", "iframe")
            or role in ("dialog", "alertdialog")
            or any(m in node_id for m in ("captcha", "challenge", "modal", "dialog", "checkpoint", "verify-wall"))
        )
        is_content = container in ("caption", "bio", "comment", "description", "user_content", "feed_caption") or any(
            m in node_id for m in ("caption", "bio", "comment", "video-desc", "user-desc")
        )
        if clickable:
            n_click += 1
            if not is_hard_denied_button(text) and text.lower() in _SAFE_DISMISS_LABELS:
                has_popup_dismiss = True
        if is_modal:
            modal_container = True
            modal_items.append(f"btn({text})" if clickable else text)
            if clickable and is_hard_denied_button(text):
                has_hard_deny = True
        elif clickable:
            if is_hard_denied_button(text):
                has_hard_deny = True
            btn_items.append(text)
        elif is_content:
            content_items.append(text[:180])
        else:
            ui_items.append(text[:160])

    if title_clean:
        ui_items.insert(0, f"title:{title_clean}")

    eff_player = bool(active_player and not modal_container)
    flags: list[str] = []
    if modal_container:
        flags.append("modal_container")
    if bool(dom.get("has_captcha_iframe")):
        flags.append("captcha_iframe")
    if eff_player:
        flags.append("active_player")
    if not (modal_items or btn_items or ui_items or content_items):
        flags.append("empty_tree")
    if has_hard_deny:
        flags.append("has_hard_deny_btn")

    modal_s = _dedupe_join(modal_items, max_items=10, max_chars=240)
    btn_s = _dedupe_join(btn_items, max_items=14, max_chars=240)
    ui_s = _dedupe_join(ui_items, max_items=14, max_chars=240)
    content_s = _dedupe_join(content_items, max_items=6, max_chars=180)
    sys_s = _dedupe_join(sys_items, max_items=6, max_chars=120)

    n_elems = len(nodes) if isinstance(nodes, Sequence) else (len(btn_items) + len(ui_items))
    header = (
        f"[PLAT={plat}] [SRC=dom]"
        + (f" [URL={url_clean}]" if url_clean else "")
        + f" [STRUCT n={n_elems} click={n_click} edit={n_edit} dlg={int(modal_container)} "
          f"web={int(has_webview)} plyr={int(eff_player)} nav={int(has_nav_tabs)} dism={int(has_popup_dismiss)}]"
        + (f" [FLAGS={','.join(flags)}]" if flags else "")
    )

    sections = [header]
    if modal_s:
        sections.append(f"[MODAL] {modal_s}")
    if btn_s:
        sections.append(f"[BTN] {btn_s}")
    if ui_s:
        sections.append(f"[UI] {ui_s}")
    if content_s:
        sections.append(f"[CONTENT] {content_s}")

    summary = "\n".join(sections)[:max_chars]
    feats = StructuralFeatures(
        source="dom",
        platform=plat,
        focused_window="",
        dom_url=url_clean,
        element_count=n_elems,
        modal_container=modal_container,
        active_player=eff_player,
        system_dialog=False,
        vision_ocr_only=False,
        has_hard_deny_button=has_hard_deny,
        caption_node_count=len(content_items),
        ui_node_count=len(ui_items) + len(btn_items),
        modal_text=modal_s,
        ui_text=ui_s,
        button_text=btn_s,
        content_text=content_s,
        system_text=sys_s,
        n_click=n_click,
        n_edit=n_edit,
        has_dialog=modal_container,
        has_webview=has_webview,
        has_nav_tabs=has_nav_tabs,
        has_popup_dismiss=has_popup_dismiss,
        top_rids="",
        foreground_pkg="browser_dom",
    )
    return summary, feats


def serialize_ui_screen(
    screen_input: Sequence[Any] | Mapping[str, Any] | str,
    *,
    platform: str = "",
    focused_window: str = "",
    scrub_pii: bool = True,
    max_chars: int = 1200,
) -> tuple[str, StructuralFeatures]:
    """Unified entry point accepting Android `Element` lists, browser DOM dicts, or raw summary text."""
    if isinstance(screen_input, Mapping):
        return serialize_dom(screen_input, platform=platform, scrub_pii=scrub_pii, max_chars=max_chars)
    if isinstance(screen_input, str):
        clean = scrub_pii_text(screen_input) if scrub_pii else screen_input
        feats = StructuralFeatures(
            source="text",
            platform=(platform or "unknown").lower(),
            focused_window=focused_window,
            dom_url="",
            element_count=1 if clean else 0,
            modal_container="[MODAL]" in clean,
            active_player="active_player" in clean and "[MODAL]" not in clean,
            system_dialog="system_dialog" in clean,
            vision_ocr_only="vision_ocr" in clean,
            has_hard_deny_button=is_hard_denied_button(clean),
            caption_node_count=1 if "[CONTENT]" in clean else 0,
            ui_node_count=1 if "[UI]" in clean or "[BTN]" in clean else 0,
            modal_text="",
            ui_text=clean[:300],
            button_text="",
            content_text="",
            system_text="",
        )
        return clean[:max_chars], feats
    return serialize_elements(
        screen_input,
        platform=platform,
        focused_window=focused_window,
        scrub_pii=scrub_pii,
        max_chars=max_chars,
    )


serialize_ui_tree = serialize_ui_screen


# ---------------------------------------------------------------------------
# Zero-Dependency WordPiece Tokenizer (reads HF `tokenizer.json` directly)
# ---------------------------------------------------------------------------


def _is_punctuation(ch: str) -> bool:
    cp = ord(ch)
    if (33 <= cp <= 47) or (58 <= cp <= 64) or (91 <= cp <= 96) or (123 <= cp <= 126):
        return True
    return unicodedata.category(ch).startswith("P")


def _strip_accents(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", text) if unicodedata.category(ch) != "Mn")


class WordPieceTokenizer:
    """Fast BERT/MiniLM/BGE WordPiece tokenizer backed by `tokenizers` if installed, else pure Python."""

    def __init__(
        self,
        vocab: Mapping[str, int],
        *,
        unk_token: str = "[UNK]",
        cls_token: str = "[CLS]",
        sep_token: str = "[SEP]",
        pad_token: str = "[PAD]",
        lowercase: bool = True,
        continuing_prefix: str = "##",
        hf_tokenizer: Any = None,
    ) -> None:
        self.vocab: dict[str, int] = {str(k): int(v) for k, v in vocab.items()}
        self.unk_token = unk_token
        self.cls_token = cls_token
        self.sep_token = sep_token
        self.pad_token = pad_token
        self.unk_id = self.vocab.get(unk_token, 100)
        self.cls_id = self.vocab.get(cls_token, 101)
        self.sep_id = self.vocab.get(sep_token, 102)
        self.pad_id = self.vocab.get(pad_token, 0)
        self.lowercase = lowercase
        self.continuing_prefix = continuing_prefix
        self._hf_tokenizer = hf_tokenizer
        self._hf_compiled_cache: dict[int, Any] = {}

    @classmethod
    def from_file(cls, path: str | Path) -> "WordPieceTokenizer":
        fpath = Path(path)
        hf_tok = None
        try:
            from tokenizers import Tokenizer as _HfTokenizer  # type: ignore[import-not-found]

            hf_tok = _HfTokenizer.from_file(str(fpath))
        except Exception:
            hf_tok = None

        raw = json.loads(fpath.read_text(encoding="utf-8"))
        model_cfg = raw.get("model") or {}
        vocab = model_cfg.get("vocab") or {}
        if not isinstance(vocab, dict) or not vocab:
            raise ValueError(f"Invalid tokenizer.json (missing WordPiece vocab): {fpath}")
        unk = str(model_cfg.get("unk_token") or "[UNK]")
        prefix = str(model_cfg.get("continuing_subword_prefix") or "##")
        norm_cfg = raw.get("normalizer") or {}
        lowercase = bool(norm_cfg.get("lowercase", True))
        return cls(
            vocab,
            unk_token=unk,
            lowercase=lowercase,
            continuing_prefix=prefix,
            hf_tokenizer=hf_tok,
        )

    def _basic_tokenize(self, text: str) -> list[str]:
        s = text.lower() if self.lowercase else text
        s = _strip_accents(s)
        tokens: list[str] = []
        buf: list[str] = []
        for ch in s:
            if ch.isspace():
                if buf:
                    tokens.append("".join(buf))
                    buf.clear()
            elif _is_punctuation(ch):
                if buf:
                    tokens.append("".join(buf))
                    buf.clear()
                tokens.append(ch)
            else:
                buf.append(ch)
        if buf:
            tokens.append("".join(buf))
        return tokens

    def _wordpiece(self, word: str) -> list[int]:
        if len(word) > 100:
            return [self.unk_id]
        if word in self.vocab:
            return [self.vocab[word]]
        out: list[int] = []
        start = 0
        n = len(word)
        while start < n:
            end = n
            found_id: int | None = None
            while start < end:
                sub = word[start:end]
                if start > 0:
                    sub = self.continuing_prefix + sub
                tid = self.vocab.get(sub)
                if tid is not None:
                    found_id = tid
                    break
                end -= 1
            if found_id is None:
                return [self.unk_id]
            out.append(found_id)
            start = end
        return out

    def encode(self, text: str, *, max_length: int = 192) -> dict[str, np.ndarray]:
        max_len = max(8, int(max_length))
        if self._hf_tokenizer is not None:
            try:
                if hasattr(self._hf_tokenizer, "enable_truncation"):
                    self._hf_tokenizer.enable_truncation(max_length=max_len)
                    if hasattr(self._hf_tokenizer, "no_padding"):
                        self._hf_tokenizer.no_padding()
                    enc = self._hf_tokenizer.encode(text)
                else:
                    ct = self._hf_compiled_cache.get(max_len)
                    if ct is None:
                        import tokenizers as _tok_mod  # type: ignore[import-not-found]

                        self._hf_tokenizer.padding = None
                        if hasattr(_tok_mod, "Truncation"):
                            self._hf_tokenizer.truncation = _tok_mod.Truncation(max_length=max_len)
                        ct = self._hf_tokenizer.compile()
                        self._hf_compiled_cache[max_len] = ct
                    enc = ct.encode(text)
                ids = list(enc.ids)[:max_len]
                mask = list(enc.attention_mask)[:max_len]
                tti = list(enc.type_ids)[:max_len] if getattr(enc, "type_ids", None) else [0] * len(ids)
                return {
                    "input_ids": np.asarray([ids], dtype=np.int64),
                    "attention_mask": np.asarray([mask], dtype=np.int64),
                    "token_type_ids": np.asarray([tti], dtype=np.int64),
                }
            except Exception:
                pass

        piece_ids: list[int] = [self.cls_id]
        budget = max_len - 2
        for word in self._basic_tokenize(text):
            w_ids = self._wordpiece(word)
            if len(piece_ids) - 1 + len(w_ids) > budget:
                rem = budget - (len(piece_ids) - 1)
                if rem > 0:
                    piece_ids.extend(w_ids[:rem])
                break
            piece_ids.extend(w_ids)
        piece_ids.append(self.sep_id)
        seq_len = len(piece_ids)
        return {
            "input_ids": np.asarray([piece_ids], dtype=np.int64),
            "attention_mask": np.ones((1, seq_len), dtype=np.int64),
            "token_type_ids": np.zeros((1, seq_len), dtype=np.int64),
        }


# ---------------------------------------------------------------------------
# Pure-NumPy Softmax & Image Preprocessing
# ---------------------------------------------------------------------------

_IMAGENET_MEAN = np.asarray([0.485, 0.456, 0.406], dtype=np.float32).reshape(3, 1, 1)
_IMAGENET_STD = np.asarray([0.229, 0.224, 0.225], dtype=np.float32).reshape(3, 1, 1)


def softmax_probs(logits: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    t = max(1e-4, float(temperature))
    x = np.asarray(logits, dtype=np.float64) / t
    x = x - np.max(x, axis=-1, keepdims=True)
    ex = np.exp(x)
    return (ex / np.sum(ex, axis=-1, keepdims=True)).astype(np.float32)


try:
    import cv2 as _cv2  # type: ignore[import-not-found]
except Exception:  # noqa: BLE001
    _cv2 = None


def preprocess_frame_for_m2b(
    frame: Any,
    *,
    image_size: int = 224,
    bgr: bool = True,
) -> np.ndarray:
    """Convert BGR/RGB ndarray, PIL Image, or file Path into NCHW float32 `(1, 3, H, W)` tensor."""
    from PIL import Image

    arr: np.ndarray | None = None
    img: Image.Image | None = None
    need_bgr_flip = False
    if isinstance(frame, (str, Path)):
        img = Image.open(frame).convert("RGB")
    elif isinstance(frame, Image.Image):
        img = frame if frame.mode == "RGB" else frame.convert("RGB")
    else:
        arr = np.asarray(frame)
        if arr.ndim == 2:
            arr = np.stack([arr, arr, arr], axis=-1)
        elif arr.ndim == 3 and arr.shape[2] == 4:
            arr = arr[:, :, :3]
            need_bgr_flip = bool(bgr)
        elif arr.ndim == 3 and arr.shape[2] == 3:
            need_bgr_flip = bool(bgr)
        else:
            raise ValueError(f"Unsupported frame shape for M2b: {arr.shape}")
        if arr.dtype != np.uint8:
            arr = np.clip(arr, 0, 255).astype(np.uint8)

    if arr is not None and _cv2 is not None:
        # Resize contiguous BGR/RGB ndarray BEFORE channel swap (0.24 ms vs 16 ms on 1080x2460!)
        if arr.shape[0] != image_size or arr.shape[1] != image_size:
            arr = _cv2.resize(arr, (image_size, image_size), interpolation=_cv2.INTER_LINEAR)
        if need_bgr_flip:
            arr = arr[:, :, ::-1]
        rgb = arr.astype(np.float32) * (1.0 / 255.0)
    else:
        if img is None:
            assert arr is not None
            if need_bgr_flip:
                arr = arr[:, :, ::-1]
            img = Image.fromarray(arr, mode="RGB")
        if img.size != (image_size, image_size):
            resample = getattr(Image, "Resampling", Image).BILINEAR
            try:
                img = img.resize((image_size, image_size), resample=resample, reducing_gap=2.0)
            except TypeError:
                img = img.resize((image_size, image_size), resample=resample)
        rgb = np.asarray(img, dtype=np.float32) * (1.0 / 255.0)

    chw = np.transpose(rgb, (2, 0, 1))
    norm = (chw - _IMAGENET_MEAN) / _IMAGENET_STD
    return np.ascontiguousarray(norm[np.newaxis, :, :, :], dtype=np.float32)


# ---------------------------------------------------------------------------
# Assessment Dataclasses & Threshold Config
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScreenGuardConfig:
    """Calibrated fail-closed thresholds for M2 dual-modality fusion."""

    guard0_escalate_threshold: float = 0.65
    guard0_hazard_threshold: float | None = None
    visual_escalate_threshold: float = 0.65
    caption_override_min_safe: float = 0.85
    caption_override_max_hazard: float = 0.10
    visual_override_min_normal: float = 0.80
    visual_override_max_hazard: float = 0.10
    popup_action_threshold: float = 0.60
    max_seq_len: int = 128
    image_size: int = 224


@dataclass(frozen=True)
class TreePrediction:
    guard0_label: str
    guard0_probs: dict[str, float]
    screen_state_label: str
    screen_state_probs: dict[str, float]
    popup_action_label: str
    popup_action_probs: dict[str, float]
    latency_ms: float
    serialized_summary: str


@dataclass(frozen=True)
class VisionPrediction:
    visual_label: str
    visual_probs: dict[str, float]
    latency_ms: float


@dataclass(frozen=True)
class ScreenGuardAssessment:
    """Unified output returned by `ScreenGuardML.assess(...)`."""

    available: bool
    structural: StructuralFeatures
    tree: TreePrediction | None = None
    vision: VisionPrediction | None = None
    guard0_hazard_kind: str | None = None  # "captcha" | "password" | "2fa" | "logged_out" | "checkpoint" | None
    guard0_raw_label: str = "safe"  # Preserves 6-class label ("checkpoint" distinct from "captcha")
    guard0_hazard_prob: float = 0.0
    guard0_reason: str = ""
    screen_state: str = "unknown"
    popup_action: str = "none"
    caption_false_positive_cleared: bool = False
    total_ms: float = 0.0
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "platform": self.structural.platform,
            "source": self.structural.source,
            "guard0_hazard_kind": self.guard0_hazard_kind,
            "guard0_raw_label": self.guard0_raw_label,
            "guard0_hazard_prob": round(self.guard0_hazard_prob, 4),
            "guard0_reason": self.guard0_reason,
            "screen_state": self.screen_state,
            "popup_action": self.popup_action,
            "caption_false_positive_cleared": self.caption_false_positive_cleared,
            "total_ms": round(self.total_ms, 2),
            "tree_ms": round(self.tree.latency_ms, 2) if self.tree else None,
            "vision_ms": round(self.vision.latency_ms, 2) if self.vision else None,
            "visual_state": self.vision.visual_label if self.vision else None,
            "error": self.error,
        }


# ---------------------------------------------------------------------------
# Fail-Closed Decision Fusion (Pure Python -> Independently Unit-Testable)
# ---------------------------------------------------------------------------


def _top_hazard(probs: Mapping[str, float], hazard_labels: frozenset[str]) -> tuple[str, float, float]:
    best_lbl = ""
    best_p = 0.0
    total_p = 0.0
    for lbl in hazard_labels:
        p = float(probs.get(lbl, 0.0))
        total_p += p
        if p > best_p:
            best_p = p
            best_lbl = lbl
    return best_lbl, best_p, min(1.0, total_p)


def fuse_guard0_decision(
    *,
    deterministic_hit: tuple[str, str, str] | None,
    deterministic_caption_only: bool,
    structural: StructuralFeatures,
    tree: TreePrediction | None,
    vision: VisionPrediction | None,
    config: ScreenGuardConfig = ScreenGuardConfig(),
    is_posting_screen: bool = False,
) -> tuple[tuple[str, str, str] | None, bool, str]:
    """Combine deterministic Guard-0 result with M2a + M2b predictions under fail-closed invariants.

    Returns ``(final_guard0_hit, caption_false_positive_cleared, note)``.
    """
    # 1. Phone-scope hardware/transport stops (adb_lost, battery, heat) are NEVER touched by ML.
    if deterministic_hit is not None and deterministic_hit[0] == "phone":
        return deterministic_hit, False, "phone_scope_preserved"

    # 2. Hard-confirmed Guard-0 stops (modal/webview/challenge window/non-caption UI) NEVER overridden.
    if deterministic_hit is not None:
        if not deterministic_caption_only or structural.modal_container or structural.system_dialog:
            return deterministic_hit, False, "hard_guard0_preserved"

        # Ambiguous caption-only keyword hit (e.g. "puzzle" or "verify" in creator bio/caption).
        # Require high-confidence agreement before clearing; otherwise FAIL CLOSED.
        if tree is None:
            return deterministic_hit, False, "fail_closed_no_m2a"
        p_safe = float(tree.guard0_probs.get("safe", 0.0))
        _, _, p_tree_haz = _top_hazard(tree.guard0_probs, GUARD0_HAZARD_LABELS)
        tree_agrees_safe = (
            tree.guard0_label == "safe"
            and p_safe >= config.caption_override_min_safe
            and p_tree_haz <= config.caption_override_max_hazard
            and tree.screen_state_label in SAFE_CONTENT_STATES
            and tree.popup_action_label != "stop_needs_human"
        )
        if not tree_agrees_safe:
            return deterministic_hit, False, f"fail_closed_m2a_disagrees(p_safe={p_safe:.2f},state={tree.screen_state_label})"

        if vision is not None:
            p_norm = float(vision.visual_probs.get("normal_app_ui", 0.0))
            _, _, p_vis_haz = _top_hazard(vision.visual_probs, VISUAL_HAZARD_LABELS)
            vis_agrees_safe = (
                vision.visual_label == "normal_app_ui"
                and p_norm >= config.visual_override_min_normal
                and p_vis_haz <= config.visual_override_max_hazard
            )
            if not vis_agrees_safe:
                return deterministic_hit, False, f"fail_closed_m2b_disagrees(vis={vision.visual_label},p_norm={p_norm:.2f})"
        elif structural.vision_ocr_only and not structural.active_player:
            # Pure OCR without structural Android player IDs requires visual M2b confirmation to override.
            return deterministic_hit, False, "fail_closed_ocr_requires_m2b"

        return None, True, f"caption_fp_cleared(p_safe={p_safe:.2f},state={tree.screen_state_label})"

    # 3. Deterministic returned None -> Additive fail-closed escalation from M2a / M2b.
    if tree is not None:
        best_lbl, best_p, total_p = _top_hazard(tree.guard0_probs, GUARD0_HAZARD_LABELS)
        p_not_safe = max(0.0, min(1.0, 1.0 - float(tree.guard0_probs.get("safe", 0.0))))
        effective_p = max(best_p, total_p, p_not_safe)
        eff_thr = (
            float(config.guard0_hazard_threshold)
            if config.guard0_hazard_threshold is not None
            else float(config.guard0_escalate_threshold)
        )
        if best_lbl and effective_p >= eff_thr:
            # Mirror recovery.py's posting-screen rule for logged_out footers, never for captcha/password/2fa/checkpoint
            if not (best_lbl == "logged_out" and is_posting_screen):
                mapped = "captcha" if best_lbl == "checkpoint" else best_lbl
                return (
                    ("brand", mapped, f"ML screen guard (M2a) detected {best_lbl} (p={effective_p:.2f})"),
                    False,
                    f"m2a_escalated:{best_lbl}",
                )

    if vision is not None:
        v_lbl, v_p, v_total = _top_hazard(vision.visual_probs, VISUAL_HAZARD_LABELS)
        effective_vp = max(v_p, v_total)
        if v_lbl and effective_vp >= config.visual_escalate_threshold:
            kind = "captcha" if v_lbl == "captcha_slider_or_grid" else "logged_out"
            if v_lbl == "checkpoint_or_login_wall" and is_posting_screen:
                return None, False, "m2b_login_ignored_on_posting_screen"
            return (
                ("brand", kind, f"ML visual guard (M2b) detected {v_lbl} (p={effective_vp:.2f})"),
                False,
                f"m2b_escalated:{v_lbl}",
            )

    return None, False, "clear"


def safe_popup_recommendation(
    assessment: ScreenGuardAssessment,
    *,
    candidate_button_label: str = "",
) -> str:
    """Enforce HARD_DENY_WORDS and Guard-0 stop invariants on any ML popup recommendation."""
    if assessment.guard0_hazard_kind is not None:
        return "stop_needs_human"
    if assessment.tree is not None and assessment.tree.popup_action_label == "stop_needs_human":
        return "stop_needs_human"
    if candidate_button_label and is_hard_denied_button(candidate_button_label):
        return "none"
    if assessment.popup_action == "safe_dismiss" and candidate_button_label and is_denied_button(candidate_button_label):
        return "press_back"
    return assessment.popup_action


# ---------------------------------------------------------------------------
# Local CPU ONNX Inference Engine (`M2a` Tree/DOM + `M2b` Vision)
# ---------------------------------------------------------------------------


def _default_models_dir() -> Path:
    env_dir = os.environ.get(ENV_MODEL_DIR, "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path(__file__).resolve().parent.parent / "models" / "screen_guard"


def is_enabled() -> bool:
    """Return True only when opt-in env flag `ROBOTAPP_ML_SCREEN_GUARD=1` is explicitly set."""
    raw = os.environ.get(ENV_ENABLE_FLAG, "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _find_first(base: Path, names: Sequence[str]) -> Path | None:
    for name in names:
        cand = base / name
        if cand.is_file():
            return cand
    return None


class ScreenGuardML:
    """Standalone CPU ONNX inference engine for M2a (UI-Tree/DOM) and M2b (Visual)."""

    def __init__(
        self,
        model_dir: str | Path | None = None,
        *,
        config: ScreenGuardConfig | None = None,
        intra_op_threads: int | None = None,
    ) -> None:
        self.model_dir = Path(model_dir) if model_dir is not None else _default_models_dir()
        self.config = config or ScreenGuardConfig()
        if intra_op_threads is not None:
            self.intra_op_threads = max(1, int(intra_op_threads))
        else:
            try:
                self.intra_op_threads = max(1, int(os.environ.get(ENV_THREADS, "4")))
            except ValueError:
                self.intra_op_threads = 4

        self._lock = threading.Lock()
        self._loaded = False
        self._tree_sess: Any = None
        self._tree_input_names: set[str] = set()
        self._tree_output_names: list[str] = []
        self._tokenizer: WordPieceTokenizer | None = None
        self._tree_temps: dict[str, float] = {"guard0": 1.0, "screen_state": 1.0, "popup_action": 1.0}
        self._tree_max_len: int = self.config.max_seq_len
        self._guard0_hazard_threshold: float | None = self.config.guard0_hazard_threshold

        self._vision_sess: Any = None
        self._vision_input_name: str = "pixel_values"
        self._vision_output_name: str = "logits"
        self._vision_temp: float = 1.0
        self._vision_bias: np.ndarray = np.zeros((len(VISUAL_STATE_LABELS),), dtype=np.float32)
        self._vision_image_size: int = self.config.image_size
        self.load_error: str = ""

    @property
    def has_tree_model(self) -> bool:
        self._ensure_loaded()
        return self._tree_sess is not None and self._tokenizer is not None

    @property
    def has_vision_model(self) -> bool:
        self._ensure_loaded()
        return self._vision_sess is not None

    @property
    def available(self) -> bool:
        self._ensure_loaded()
        return self.has_tree_model or self.has_vision_model

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            self._loaded = True
            if not self.model_dir.is_dir():
                return
            try:
                import onnxruntime as ort  # type: ignore[import-not-found]
            except Exception as exc:  # noqa: BLE001
                self.load_error = f"onnxruntime unavailable: {exc}"
                return

            sess_opts = ort.SessionOptions()
            sess_opts.intra_op_num_threads = self.intra_op_threads
            sess_opts.inter_op_num_threads = 1
            sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

            # Load M2a (UI-Tree / DOM 3-head ONNX)
            m2a_onnx = _find_first(
                self.model_dir,
                ("m2a_tree_int8.onnx", "m2a_tree_fp32.onnx", "m2a/model_int8.onnx", "m2a/model_fp32.onnx"),
            )
            tok_json = _find_first(
                self.model_dir,
                ("tokenizer.json", "m2a/tokenizer.json"),
            )
            if m2a_onnx is not None and tok_json is not None:
                try:
                    self._tokenizer = WordPieceTokenizer.from_file(tok_json)
                    self._tree_sess = ort.InferenceSession(
                        str(m2a_onnx),
                        sess_options=sess_opts,
                        providers=["CPUExecutionProvider"],
                    )
                    self._tree_input_names = {i.name for i in self._tree_sess.get_inputs()}
                    self._tree_output_names = [o.name for o in self._tree_sess.get_outputs()]
                    meta_p = _find_first(self.model_dir, ("m2a_meta.json", "m2a/model_meta.json"))
                    if meta_p is not None:
                        meta = json.loads(meta_p.read_text(encoding="utf-8"))
                        temps = meta.get("temperatures") or {}
                        for k in ("guard0", "screen_state", "popup_action"):
                            if k in temps:
                                self._tree_temps[k] = float(temps[k])
                        if "max_length" in meta:
                            self._tree_max_len = int(meta["max_length"])
                        if self._guard0_hazard_threshold is None and "guard0_hazard_threshold" in meta:
                            self._guard0_hazard_threshold = float(meta["guard0_hazard_threshold"])
                except Exception as exc:  # noqa: BLE001
                    self.load_error = f"M2a load failed: {exc}"
                    self._tree_sess = None
                    self._tokenizer = None

            # Load M2b (Visual 224x224 5-class ONNX)
            m2b_onnx = _find_first(
                self.model_dir,
                ("m2b_vision_int8.onnx", "m2b_vision_fp32.onnx", "m2b/model_int8.onnx", "m2b/model_fp32.onnx"),
            )
            if m2b_onnx is not None:
                try:
                    self._vision_sess = ort.InferenceSession(
                        str(m2b_onnx),
                        sess_options=sess_opts,
                        providers=["CPUExecutionProvider"],
                    )
                    self._vision_input_name = self._vision_sess.get_inputs()[0].name
                    self._vision_output_name = self._vision_sess.get_outputs()[0].name
                    meta_p = _find_first(self.model_dir, ("m2b_meta.json", "m2b/model_meta.json"))
                    if meta_p is not None:
                        meta = json.loads(meta_p.read_text(encoding="utf-8"))
                        if "temperature" in meta:
                            self._vision_temp = float(meta["temperature"])
                        if "image_size" in meta:
                            self._vision_image_size = int(meta["image_size"])
                        bias_raw = meta.get("class_logit_bias")
                        if isinstance(bias_raw, Sequence) and len(bias_raw) == len(VISUAL_STATE_LABELS):
                            self._vision_bias = np.asarray(bias_raw, dtype=np.float32)
                except Exception as exc:  # noqa: BLE001
                    self.load_error = f"{self.load_error}; M2b load failed: {exc}".strip("; ")
                    self._vision_sess = None

    def predict_tree(
        self,
        screen_input: Sequence[Any] | Mapping[str, Any] | str,
        *,
        platform: str = "",
        focused_window: str = "",
    ) -> tuple[TreePrediction | None, StructuralFeatures]:
        summary, structural = serialize_ui_screen(
            screen_input,
            platform=platform,
            focused_window=focused_window,
            scrub_pii=True,
        )
        if not self.has_tree_model:
            return None, structural
        assert self._tokenizer is not None and self._tree_sess is not None
        t0 = time.perf_counter()
        enc = self._tokenizer.encode(summary, max_length=self._tree_max_len)
        feed = {k: v for k, v in enc.items() if k in self._tree_input_names}
        outputs = self._tree_sess.run(self._tree_output_names, feed)
        out_map = dict(zip(self._tree_output_names, outputs))
        latency_ms = (time.perf_counter() - t0) * 1000.0

        # Resolve 3 heads either by canonical output names or positional order (6, 14, 4)
        g0_logits = out_map.get("guard0_logits")
        st_logits = out_map.get("screen_state_logits")
        pa_logits = out_map.get("popup_action_logits")
        if g0_logits is None and len(outputs) >= 3:
            g0_logits, st_logits, pa_logits = outputs[0], outputs[1], outputs[2]
        elif g0_logits is None and len(outputs) == 1:
            # Combined concatenated logits [6 + 14 + 4 = 24]
            flat = np.asarray(outputs[0])
            g0_logits = flat[:, : len(GUARD0_LABELS)]
            st_logits = flat[:, len(GUARD0_LABELS) : len(GUARD0_LABELS) + len(SCREEN_STATE_LABELS)]
            pa_logits = flat[:, len(GUARD0_LABELS) + len(SCREEN_STATE_LABELS) :]

        g0_p = softmax_probs(g0_logits[0], self._tree_temps["guard0"])
        st_p = softmax_probs(st_logits[0], self._tree_temps["screen_state"])
        pa_p = softmax_probs(pa_logits[0], self._tree_temps["popup_action"])

        g0_dict = {lbl: float(g0_p[i]) for i, lbl in enumerate(GUARD0_LABELS)}
        st_dict = {lbl: float(st_p[i]) for i, lbl in enumerate(SCREEN_STATE_LABELS)}
        pa_dict = {lbl: float(pa_p[i]) for i, lbl in enumerate(POPUP_ACTION_LABELS)}

        pred = TreePrediction(
            guard0_label=GUARD0_LABELS[int(np.argmax(g0_p))],
            guard0_probs=g0_dict,
            screen_state_label=SCREEN_STATE_LABELS[int(np.argmax(st_p))],
            screen_state_probs=st_dict,
            popup_action_label=POPUP_ACTION_LABELS[int(np.argmax(pa_p))],
            popup_action_probs=pa_dict,
            latency_ms=latency_ms,
            serialized_summary=summary,
        )
        return pred, structural

    def predict_vision(self, frame: Any, *, bgr: bool = True) -> VisionPrediction | None:
        if frame is None or not self.has_vision_model:
            return None
        assert self._vision_sess is not None
        t0 = time.perf_counter()
        tensor = preprocess_frame_for_m2b(frame, image_size=self._vision_image_size, bgr=bgr)
        logits = self._vision_sess.run([self._vision_output_name], {self._vision_input_name: tensor})[0]
        latency_ms = (time.perf_counter() - t0) * 1000.0
        adj_logits = np.asarray(logits[0], dtype=np.float32) + self._vision_bias
        probs = softmax_probs(adj_logits, self._vision_temp)
        p_dict = {lbl: float(probs[i]) for i, lbl in enumerate(VISUAL_STATE_LABELS)}
        return VisionPrediction(
            visual_label=VISUAL_STATE_LABELS[int(np.argmax(probs))],
            visual_probs=p_dict,
            latency_ms=latency_ms,
        )

    def assess(
        self,
        screen_input: Sequence[Any] | Mapping[str, Any] | str,
        *,
        frame: Any = None,
        bgr: bool = True,
        platform: str = "",
        focused_window: str = "",
        deterministic_hit: tuple[str, str, str] | None = None,
        deterministic_caption_only: bool = False,
        is_posting_screen: bool = False,
    ) -> ScreenGuardAssessment:
        """Run dual-modality M2a + M2b inference and apply fail-closed safety fusion."""
        t0 = time.perf_counter()
        try:
            tree_pred, structural = self.predict_tree(
                screen_input,
                platform=platform,
                focused_window=focused_window,
            )
            vision_pred = self.predict_vision(frame, bgr=bgr) if frame is not None else None
        except Exception as exc:  # noqa: BLE001 - deterministic fail-open on runtime error
            _, structural = serialize_ui_screen(screen_input, platform=platform, focused_window=focused_window)
            return ScreenGuardAssessment(
                available=False,
                structural=structural,
                guard0_hazard_kind=deterministic_hit[1] if deterministic_hit else None,
                guard0_reason=deterministic_hit[2] if deterministic_hit else "",
                total_ms=(time.perf_counter() - t0) * 1000.0,
                error=f"{type(exc).__name__}: {exc}",
            )

        if tree_pred is None and vision_pred is None:
            return ScreenGuardAssessment(
                available=False,
                structural=structural,
                guard0_hazard_kind=deterministic_hit[1] if deterministic_hit else None,
                guard0_reason=deterministic_hit[2] if deterministic_hit else "",
                total_ms=(time.perf_counter() - t0) * 1000.0,
                error=self.load_error or "no_onnx_models_installed",
            )

        eff_cfg = (
            self.config
            if self._guard0_hazard_threshold == self.config.guard0_hazard_threshold
            else ScreenGuardConfig(
                guard0_escalate_threshold=self.config.guard0_escalate_threshold,
                guard0_hazard_threshold=self._guard0_hazard_threshold,
                visual_escalate_threshold=self.config.visual_escalate_threshold,
                caption_override_min_safe=self.config.caption_override_min_safe,
                caption_override_max_hazard=self.config.caption_override_max_hazard,
                visual_override_min_normal=self.config.visual_override_min_normal,
                visual_override_max_hazard=self.config.visual_override_max_hazard,
                popup_action_threshold=self.config.popup_action_threshold,
                max_seq_len=self.config.max_seq_len,
                image_size=self.config.image_size,
            )
        )
        fused_hit, fp_cleared, _note = fuse_guard0_decision(
            deterministic_hit=deterministic_hit,
            deterministic_caption_only=deterministic_caption_only,
            structural=structural,
            tree=tree_pred,
            vision=vision_pred,
            config=eff_cfg,
            is_posting_screen=is_posting_screen,
        )

        # Preserve exact 6-class Guard-0 label ("checkpoint" vs "captcha") alongside recovery kind
        raw_g0_label = "safe"
        if fused_hit is not None:
            if _note.startswith("m2a_escalated:"):
                raw_g0_label = _note.split(":", 1)[1]
            elif tree_pred is not None and tree_pred.guard0_label in GUARD0_HAZARD_LABELS:
                raw_g0_label = tree_pred.guard0_label
            elif fused_hit[1] in GUARD0_LABELS:
                raw_g0_label = fused_hit[1]
            else:
                raw_g0_label = "captcha"
        elif tree_pred is not None:
            raw_g0_label = "safe" if fp_cleared else tree_pred.guard0_label

        # Compute consolidated hazard probability & screen state
        haz_prob = 0.0
        if tree_pred is not None:
            _, _, p_th = _top_hazard(tree_pred.guard0_probs, GUARD0_HAZARD_LABELS)
            haz_prob = max(haz_prob, p_th, 1.0 - float(tree_pred.guard0_probs.get("safe", 0.0)))
        if vision_pred is not None:
            _, _, p_vh = _top_hazard(vision_pred.visual_probs, VISUAL_HAZARD_LABELS)
            haz_prob = max(haz_prob, p_vh)

        if tree_pred is not None:
            screen_state = tree_pred.screen_state_label
            popup_action = tree_pred.popup_action_label
        else:
            screen_state = "unknown"
            popup_action = "none"

        # Visual-only ANR/shade/blank signal when tree is absent or empty
        if vision_pred is not None and (tree_pred is None or structural.element_count == 0):
            if vision_pred.visual_label == "system_anr_or_shade":
                screen_state = "popup_system_or_anr"
            elif vision_pred.visual_label == "blank_or_loading":
                screen_state = "blank_or_loading"
            elif vision_pred.visual_label == "captcha_slider_or_grid":
                screen_state = "captcha_or_checkpoint"
            elif vision_pred.visual_label == "checkpoint_or_login_wall":
                screen_state = "auth_or_login_wall"

        if fused_hit is not None:
            popup_action = "stop_needs_human"

        return ScreenGuardAssessment(
            available=True,
            structural=structural,
            tree=tree_pred,
            vision=vision_pred,
            guard0_hazard_kind=fused_hit[1] if fused_hit else None,
            guard0_raw_label=raw_g0_label,
            guard0_hazard_prob=haz_prob,
            guard0_reason=fused_hit[2] if fused_hit else "",
            screen_state=screen_state,
            popup_action=popup_action,
            caption_false_positive_cleared=fp_cleared,
            total_ms=(time.perf_counter() - t0) * 1000.0,
        )


# ---------------------------------------------------------------------------
# Process-Wide Lazy Singleton (Zero Cost When Env Flag Is Off)
# ---------------------------------------------------------------------------

_SINGLETON_LOCK = threading.Lock()
_SINGLETON: ScreenGuardML | None = None
_SINGLETON_DIR: Path | None = None


def get_screen_guard(model_dir: str | Path | None = None) -> ScreenGuardML | None:
    """Return process-wide `ScreenGuardML` when `ROBOTAPP_ML_SCREEN_GUARD=1`, else None."""
    if not is_enabled():
        return None
    global _SINGLETON, _SINGLETON_DIR
    target = Path(model_dir).expanduser() if model_dir is not None else _default_models_dir()
    with _SINGLETON_LOCK:
        if _SINGLETON is None or _SINGLETON_DIR != target:
            _SINGLETON = ScreenGuardML(model_dir=target)
            _SINGLETON_DIR = target
        return _SINGLETON


def reset_screen_guard_cache() -> None:
    """Reset the singleton cache (used in unit tests when switching env flags or model dirs)."""
    global _SINGLETON, _SINGLETON_DIR
    with _SINGLETON_LOCK:
        _SINGLETON = None
        _SINGLETON_DIR = None
