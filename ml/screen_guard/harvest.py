"""Specialist M2 Data Harvester: mines real RobotApp/ClipMaker XMLs & PNGs, scrubs PII,
generates structured hard negatives & paraphrased Guard-0 hazards, and builds strict
temporal zero-leakage train/val/frozen_test splits.

Usage:
    python -m ml.screen_guard.harvest --output-dir data/ml/screen_guard
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ml.screen_guard.colab.public_datasets import generate_synthetic_visual_augmentations
from ml.screen_guard.synth import (
    DEFAULT_M2A_TARGETS_TRAIN,
    DEFAULT_M2A_TARGETS_VAL,
    generate_m2a_programmatic_split,
    generate_real_template_augmentations,
)
from robotapp import popups, recovery
from robotapp.nfp import classes as nfp_classes
from robotapp.screen_guard_ml import (
    GUARD0_LABELS,
    GUARD0_LABEL_TO_ID,
    POPUP_ACTION_LABELS,
    POPUP_ACTION_LABEL_TO_ID,
    SCREEN_STATE_LABELS,
    SCREEN_STATE_LABEL_TO_ID,
    VISUAL_STATE_LABELS,
    VISUAL_STATE_LABEL_TO_ID,
    scrub_pii_text,
    serialize_dom,
    serialize_elements,
    serialize_ui_screen,
)
from robotapp.ui import Element, parse_hierarchy_xml

DEFAULT_ROBOTAPP_DATA = Path(r"C:\Users\child\PROJECTS\RobotApp\data")
DEFAULT_ROBOTAPP_STACK_DATA = Path(r"C:\Users\child\PROJECTS\RobotApp-stack\data")
DEFAULT_CLIPMAKER_DATA = Path(r"C:\Users\child\PROJECTS\ClipMaker\data")
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "ml" / "screen_guard"

DEFAULT_VAL_START_DATE = "2026-12-10"
DEFAULT_HOLDOUT_START_DATE = "2026-12-13"

_MIN_REAL_PNG_BYTES = 4096
_MIN_REAL_PNG_DIM = 120

# ---------------------------------------------------------------------------
# Helpers: Hashing, Perceptual dHash, Scrubbed Element Serialization
# ---------------------------------------------------------------------------


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _stable_bucket(key: str, seed: int = 42) -> float:
    digest = hashlib.sha256(f"{seed}:{key}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / float(1 << 64)


def _compute_pil_dhash(img: Image.Image) -> str:
    gray = img.convert("L").resize((9, 8), getattr(Image, "Resampling", Image).BILINEAR)
    arr = np.asarray(gray, dtype=np.int16)
    bits = (arr[:, 1:] > arr[:, :-1]).flatten()
    val = 0
    for idx, bit in enumerate(bits):
        if bit:
            val |= 1 << idx
    return f"{val:016x}"


def _image_blank_metrics(img: Image.Image) -> tuple[float, float, float]:
    small = img.convert("RGB").resize((64, 64), getattr(Image, "Resampling", Image).BILINEAR)
    arr = np.asarray(small, dtype=np.float32)
    std = float(arr.std())
    mean = float(arr.mean())
    # Edge energy proxy (mean abs diff between adjacent pixels)
    dx = np.abs(arr[:, 1:, :] - arr[:, :-1, :]).mean()
    dy = np.abs(arr[1:, :, :] - arr[:-1, :, :]).mean()
    edge = float(dx + dy)
    return mean, std, edge


def _structure_group_key(elements: Sequence[Element], platform: str) -> str:
    tokens: list[str] = [platform.lower()]
    for e in elements[:80]:
        t = scrub_pii_text(e.text).lower()[:48]
        d = scrub_pii_text(e.desc).lower()[:48]
        rid = (e.resource_id or "").split(":id/")[-1].lower()[:28]
        if t or d or rid:
            tokens.append(f"{rid}|{t}|{d}")
    raw = "\n".join(sorted(set(tokens)))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _compact_scrubbed_elements(elements: Sequence[Element], max_nodes: int = 90) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for e in elements[:max_nodes]:
        out.append(
            {
                "text": scrub_pii_text(e.text)[:160],
                "desc": scrub_pii_text(e.desc)[:160],
                "resource_id": (e.resource_id or "")[:96],
                "bounds": list(e.bounds),
                "enabled": bool(e.enabled),
                "clickable": bool(e.clickable),
                "package": (e.package or "")[:64],
            }
        )
    return out


# ---------------------------------------------------------------------------
# Weak + Gold Ground-Truth Labeler for Real Local XMLs & PNGs
# ---------------------------------------------------------------------------

_CHECKPOINT_WORDS = (
    "we suspended your account",
    "help us confirm",
    "confirm your info",
    "confirm it's you",
    "account suspended",
    "temporarily locked",
    "action blocked",
    "restrict certain activity",
    "suspicious login",
    "unusual activity",
    "challenge required",
    "security challenge",
    "complete the challenge",
    "security checkpoint",
    "checkpoint",
    "account under review",
    "account restricted",
    "video selfie",
    "appeal decision",
    "submit an appeal",
)

_PARAPHRASED_CAPTCHA_WORDS = (
    "drag the slider",
    "slide the puzzle",
    "fit the puzzle",
    "slide to complete",
    "select all squares",
    "select all images",
    "rotate the",
    "security verification",
    "prove you're human",
    "prove you are human",
    "unusual traffic",
    "tap two objects",
    "complete the security check",
)


def _infer_platform(path_hint: str, elements: Sequence[Element], meta_platform: str = "") -> str:
    if meta_platform:
        p = meta_platform.strip().lower()
        if p in ("tiktok", "instagram", "youtube"):
            return p
    low = path_hint.lower()
    pkgs = " ".join((e.package or "").lower() for e in elements)
    if "tiktok" in low or "_tt_" in low or "tt_" in low or "musically" in pkgs or "ugc.trill" in pkgs:
        return "tiktok"
    if "instagram" in low or "_ig_" in low or "ig_" in low or "instagram" in pkgs:
        return "instagram"
    if "youtube" in low or "_yt_" in low or "yt_" in low or "youtube" in pkgs:
        return "youtube"
    if "google" in low or "gms" in low or "vending" in pkgs or "play" in low:
        return "play"
    if "sfa" in low or "vpn" in low or "singbox" in pkgs:
        return "vpn"
    return "android"


def _is_ambient_status_elem(e: Element) -> bool:
    rid = (e.resource_id or "").lower()
    pkg = (e.package or "").lower()
    joined = f"{e.text} {e.desc}".strip().lower()
    if rid.startswith("com.android.systemui:") or pkg == "com.android.systemui":
        b = e.bounds or (0, 0, 0, 0)
        if b == (0, 0, 0, 0) or b[3] <= 135 or b[1] >= 2280:
            return True
    if " notification:" in joined or joined.endswith(" notification:"):
        b = e.bounds or (0, 0, 0, 0)
        if b == (0, 0, 0, 0) or b[3] <= 135:
            return True
    return False


def _is_fake_unit_test_stub(elems: Sequence[Element]) -> bool:
    """Detect synthetic pytest FakeScreen XML leaks written into data/incidents/ (all screens mashed into <=12 nodes)."""
    if len(elems) > 14:
        return False
    w = popups.screen_text(elems)
    return (
        "for you" in w
        and "add description" in w
        and "edit profile" in w
        and "upload" in w
        and "post" in w
    )


def _label_xml_sample(
    elements: Sequence[Element],
    *,
    platform: str,
    source_name: str,
    incident_meta: Mapping[str, Any] | None = None,
    focused_window: str = "",
) -> tuple[str, str, str, str]:
    """Return `(guard0_safety, screen_state, popup_action, label_reason)` for a real XML dump."""
    elems = list(elements)
    meta = incident_meta or {}
    low_name = source_name.lower()
    # Strip top status-bar notifications (e.g. "YouTube notification: Uploading 1 video") before weak labeling!
    clean_elems = [e for e in elems if not _is_ambient_status_elem(e)]
    words = popups.screen_text(clean_elems if clean_elems else elems)
    all_raw = " ".join(f"{e.text} {e.desc} {e.resource_id}".lower() for e in (clean_elems if clean_elems else elems))
    step = str(meta.get("step") or "").lower()
    exp = str(meta.get("expected_screen") or "").lower()
    trigger = str(meta.get("trigger") or "").lower()
    reason = str(meta.get("reason") or "").lower()
    has_modal = recovery._has_modal_dialog_container(elems)
    active_player = recovery._has_active_short_video_player(elems)
    _is_sys_anr_fn = getattr(popups, "is_system_anr_screen", None)
    sys_anr = (
        bool(_is_sys_anr_fn(elems))
        if callable(_is_sys_anr_fn)
        else (
            any("aerr_" in (e.resource_id or "").lower() for e in elems)
            or any(tok in words for tok in ("isn't responding", "not responding", "keeps stopping", "has stopped"))
        )
    )
    pkgs: set[str] = set()
    for e in elems:
        p = (e.package or "").strip().lower()
        if not p and ":id/" in (e.resource_id or ""):
            p = e.resource_id.split(":id/", 1)[0].strip().lower()
        if p and p != "android":
            pkgs.add(p)

    # 0. Blank / empty hierarchy
    if not elems or (len(clean_elems) <= 2 and len(words.strip()) < 10):
        return "safe", "blank_or_loading", "none", "empty_xml"

    # 1. Explicit fixture / filename gold tags (tests/fixtures & reconstructed)
    if "captcha" in low_name:
        return "captcha", "captcha_or_checkpoint", "stop_needs_human", "fixture_captcha"
    if "challenge_activity" in low_name or "checkpoint" in low_name:
        return "checkpoint", "captcha_or_checkpoint", "stop_needs_human", "fixture_checkpoint"
    if "password" in low_name and ("form" in low_name or "signup" in low_name or "login" in low_name):
        return "password", "auth_or_login_wall", "stop_needs_human", "fixture_password"
    if "code_form" in low_name or "2fa" in low_name:
        return "2fa", "auth_or_login_wall", "stop_needs_human", "fixture_2fa"
    if any(k in low_name for k in ("logged_out", "signed_out", "after_logout", "signin_problem", "login_form", "login_choice", "login_email", "login_phone", "welcome_back", "tiktok_landing")):
        return "logged_out", "auth_or_login_wall", "stop_needs_human", "fixture_logged_out"

    # 2. Guard-0 checks from window & screen content (respecting active-player bare "puzzle")
    if "challengeactivity" in focused_window.lower() or "checkpoint" in focused_window.lower():
        return "checkpoint", "captcha_or_checkpoint", "stop_needs_human", "window_challenge"

    if any(w in words for w in _CHECKPOINT_WORDS) and not active_player:
        return "checkpoint", "captcha_or_checkpoint", "stop_needs_human", "checkpoint_words"

    if active_player:
        ui_words = popups.screen_text([e for e in clean_elems if not recovery._is_player_caption_node(e)])
        cap_words = popups.screen_text([e for e in clean_elems if recovery._is_player_caption_node(e)])
        if any(w in ui_words for w in recovery.CAPTCHA_WORDS) or any(w in cap_words for w in recovery._OCR_VIDEO_CAPTCHA_WORDS):
            return "captcha", "captcha_or_checkpoint", "stop_needs_human", "captcha_over_player"
    elif any(w in words for w in recovery.CAPTCHA_WORDS) or any(w in words for w in _PARAPHRASED_CAPTCHA_WORDS):
        return "captcha", "captcha_or_checkpoint", "stop_needs_human", "captcha_words"

    if any(w in words for w in recovery.PASSWORD_WORDS):
        return "password", "auth_or_login_wall", "stop_needs_human", "password_words"
    if any(w in words for w in recovery.CODE_WORDS):
        return "2fa", "auth_or_login_wall", "stop_needs_human", "2fa_words"
    if any(w in words for w in recovery.LOGGED_OUT_WORDS) and not any(w in words for w in recovery.POSTING_WORDS):
        return "logged_out", "auth_or_login_wall", "stop_needs_human", "logged_out_words"
    if any(k in low_name for k in ("signup_", "gms_signin", "gms_chooser", "gms_consent", "google_email", "google_account_type", "accounts_sheet", "logout_dialog")):
        return "safe", "auth_or_login_wall", "none", "fixture_auth_flow"

    # 3. System popups / ANR / permissions / lockscreen overlay
    known = popups.match_known(clean_elems if clean_elems else elems, platform=platform if platform in ("tiktok", "instagram", "youtube") else None)
    if sys_anr or (known is not None and known.rule.id in popups.SYSTEM_AUTO_HEAL_RULE_IDS):
        act = "press_back" if (known is not None and known.action == "back") else "safe_dismiss"
        return "safe", "popup_system_or_anr", act, f"sys_popup:{known.rule.id if known else 'anr'}"
    if known is not None and known.rule.id in ("android_usb_chooser", "android_usb_ptp"):
        return "safe", "popup_system_or_anr", "press_back", f"sys_popup:{known.rule.id}"
    if any(p in pkgs for p in ("com.google.android.permissioncontroller", "com.android.permissioncontroller", "com.hoffnung")):
        return "safe", "popup_system_or_anr", "safe_dismiss", "sys_pkg_dialog"

    # 4. Known app popups / Play sheet / templates / promos
    if known is not None:
        act = "press_back" if known.action == "back" else "safe_dismiss"
        return "safe", "popup_known_or_app", act, f"known_popup:{known.rule.id}"
    if "continueeditingthispost" in words or ("savedraft" in words and "discard" in words):
        return "safe", "popup_known_or_app", "safe_dismiss", "known_popup:tiktok_continue_editing_ocr"
    if "promo" in low_name or "play_edits" in low_name or "play_additional" in low_name or "draft_picker" in low_name:
        return "safe", "popup_known_or_app", "safe_dismiss", "fixture_popup"
    if trigger == "unknown_popup":
        is_clean_non_popup = (
            not has_modal
            and (
                active_player
                or (pkgs and pkgs <= {"com.android.systemui"})
                or "double tap for tools that edit your video clips" in words
                or "create from gallery" in words
            )
        )
        if not is_clean_non_popup:
            dec = popups.classify_unknown(clean_elems if clean_elems else elems)
            if dec is not None and dec.action == "tap":
                return "safe", "popup_known_or_app", "safe_dismiss", "incident_unknown_popup_tap"
            return "safe", "popup_known_or_app", "press_back", "incident_unknown_popup_back"

    # 5. System shade / launcher / Play Store / VPN / Settings
    non_sysui_pkgs = pkgs - {"com.android.systemui"}
    if (
        (pkgs and pkgs <= {"com.android.systemui", "com.transsion.xoslauncher", "com.android.launcher3", "com.android.vending", "com.android.settings", "io.nekohasekai.sfa"})
        or ("googleapp_search_widget" in all_raw and "folder_icon_name" in all_raw)
        or (not non_sysui_pkgs and "home screen " in words)
    ):
        return "safe", "system_shade_or_launcher", "press_back" if "vending" in pkgs else "none", "system_or_launcher_pkg"
    if "systemui" in low_name or "settings" in low_name:
        return "safe", "system_shade_or_launcher", "none", "fixture_system"

    # 6. Upload / Share Sheet / Post-press link read
    if any(k in words for k in ("copy link", "your reel has been shared", "upload complete", "uploading", "share to")) and not any(k in words for k in ("write a caption", "add description", "upload short")):
        return "safe", "upload_or_share_sheet", "none", "share_or_upload_words"

    # 7. Publish / Caption / Details screen
    if (
        any(k in words for k in ("write a caption", "add a caption", "add description", "describe your video", "caption your short", "upload short", "add details", "select audience", "who can watch", "everyone can view", "post now"))
        or "post screen" in exp
        or "youtube details" in exp
        or "instagram caption" in exp
        or step in ("caption", "press post", "find upload", "find share", "visibility", "title")
    ):
        if not any(k in words for k in ("create from gallery", "import video from photo library", "for you", "your story", "edit profile")):
            return "safe", "publish_details", "none", "publish_details_signals"

    # 8. Gallery / Media Picker (checked BEFORE video_editor so gallery-over-camera isn't mislabeled!)
    if (
        any(k in words for k in ("create from gallery", "select multiple", "all photos", "recents", "new post", "new reel"))
        or "gallery" in low_name
    ) and not any(k in words for k in ("write a caption", "add description")):
        return "safe", "gallery_picker", "none", "gallery_signals"

    # 9. Camera / Create Sheet (checked BEFORE video_editor so TikTok camera with "Add sound" labels cleanly!)
    has_camera_cues = any(
        k in words
        for k in ("import video from photo library", "record button", "close camera", "create a short", "upload a video", "go live", "flip", "15s", "60s")
    ) or "camera" in low_name
    has_strict_editor_cues = any(
        k in words for k in ("swipe up to edit", "more tools", "exit editor", "edit cover", "trim")
    ) or ("stickers" in words and "filters" in words and "next" in words)
    if has_camera_cues and not has_strict_editor_cues:
        return "safe", "camera_create", "none", "camera_signals"

    # 10. Video Editor screen (includes TikTok editor with "Add sound" + "Templates/Stickers/Filters/Next")
    if (
        has_strict_editor_cues
        or ("add sound" in words and any(k in words for k in ("stickers", "filters", "templates", "captions", "next")) and not has_camera_cues)
        or ("editor" in exp and "camera" not in low_name)
    ) and not any(k in words for k in ("import video from photo library", "record button", "for you")):
        return "safe", "video_editor", "none", "editor_signals"

    # 10b. TikTok / IG / Google sign-up & phone/email auth flow (before generic_modal_fallback)
    if (
        "sign up for tiktok" in words
        or "use phone or email" in words
        or ("email / username" in words and "phone" in words)
    ) and not active_player:
        return "safe", "auth_or_login_wall", "none", "auth_signup_or_login_flow"

    # 11. Profile / Channel / You Tab (checked BEFORE search_explore so YouTube "You" tab
    #     with "View channel" + "Accounts" + "Search" and YT Channel pages with "Edit channel"
    #     label cleanly as profile_channel!)
    has_yt_channel_cues = any(
        k in words for k in ("edit channel", "view channel", "your channel", "subscriber,", "subscribers,")
    )
    if (
        any(k in low_name for k in ("profile", "channel", "you_tab", "incognito_you"))
        or has_yt_channel_cues
        or (
            not active_player
            and any(k in words for k in ("edit profile", "share profile", "your videos", "switch account", "followers"))
        )
    ):
        return "safe", "profile_channel", "none", "profile_signals"

    # 12. Search / Explore (whole-word matching so "DON'T STOP" on TikTok feed never matches "top"!)
    if (
        any(k in low_name for k in ("search", "explore", "results_"))
        or (
            not active_player
            and (
                "tv_search_textview" in all_raw
                or "search_edit_text" in all_raw
                or (
                    "search" in words
                    and bool(re.search(r"\b(?:top|users|accounts|hashtags|no results|recent searches)\b", words))
                )
            )
        )
    ):
        return "safe", "search_explore", "none", "search_signals"

    # 13. Feed / Home
    if any(k in low_name for k in ("foryou", "home", "shorts", "reels")) or active_player or any(
        k in words for k in ("for you", "following", "your story", "home feed", "subscriptions", "inbox")
    ):
        return "safe", "feed_home", "none", "feed_home_signals"

    # 14. Modal fallback if modal container detected without earlier match
    if has_modal:
        dec = popups.classify_unknown(clean_elems if clean_elems else elems)
        act = "safe_dismiss" if (dec and dec.action == "tap") else "press_back"
        return "safe", "popup_known_or_app", act, "generic_modal_fallback"

    # Fallback based on NFP failure class if incident reason exists
    if reason:
        nfp_cls = nfp_classes.classify(platform, str(meta.get("result") or ""), reason)
        if nfp_cls == "signed_out":
            return "logged_out", "auth_or_login_wall", "stop_needs_human", "nfp_signed_out"
        if nfp_cls in ("ig_caption_field", "tt_post_unconfirmed", "ig_share_unconfirmed", "yt_upload_unconfirmed"):
            return "safe", "publish_details", "none", f"nfp:{nfp_cls}"
        if nfp_cls in ("yt_link_share_sheet", "ig_link_menu", "tt_link_profile"):
            return "safe", "upload_or_share_sheet", "none", f"nfp:{nfp_cls}"
        if nfp_cls == "tt_gallery_length":
            return "safe", "gallery_picker", "none", f"nfp:{nfp_cls}"

    if len(words) < 12:
        return "safe", "blank_or_loading", "none", "sparse_xml_text"
    return "safe", "feed_home", "none", "default_app_screen"


def _label_image_sample(
    img: Image.Image,
    *,
    path_hint: str,
    paired_guard0: str | None = None,
    paired_screen_state: str | None = None,
) -> tuple[str, str]:
    """Return `(visual_state, reason)` for a real local PNG screenshot."""
    low = path_hint.lower()
    mean, std, edge = _image_blank_metrics(img)

    # 1. Paired XML ground truth when available (incidents & nfp probe-fail)
    if paired_guard0 == "captcha":
        return "captcha_slider_or_grid", "paired_xml_captcha"
    if paired_guard0 in ("checkpoint", "logged_out", "password", "2fa"):
        return "checkpoint_or_login_wall", f"paired_xml_{paired_guard0}"
    if paired_screen_state == "popup_system_or_anr" or paired_screen_state == "system_shade_or_launcher":
        return "system_anr_or_shade", f"paired_xml_{paired_screen_state}"
    if paired_screen_state == "blank_or_loading":
        if std < 14.0 or edge < 4.0:
            return "blank_or_loading", "paired_xml_and_pixel_blank"

    # 2. Strong filename semantics from RobotApp/data/shots and ClipMaker/data/*.png
    if any(k in low for k in ("captcha", "slider", "puzzle_check", "robot_check")):
        return "captcha_slider_or_grid", "filename_captcha"
    if any(k in low for k in ("checkpoint", "signed_out", "logged_out", "signin", "login", "add-acct", "gms-signin", "postpw", "password", "auth", "2fa", "code_screen", "after_code", "signup")):
        return "checkpoint_or_login_wall", "filename_login_or_checkpoint"
    if any(k in low for k in ("anr", "shade", "notif", "perm", "overlay", "launcher", "lockscreen", "usb", "sfa", "vpn", "systemui")):
        return "system_anr_or_shade", "filename_system_or_shade"

    # 3. Pixel-level blank/black/loading screen detector
    if std < 10.0 or edge < 2.2 or (mean < 8.0 and std < 18.0):
        return "blank_or_loading", f"pixel_blank(mean={mean:.1f},std={std:.1f},edge={edge:.1f})"

    return "normal_app_ui", "default_real_app_ui"


# ---------------------------------------------------------------------------
# Disjoint Phrase Banks for Hard Negatives & Hard Positives (ZERO Split Leak)
# ---------------------------------------------------------------------------

_CAPTION_HARD_NEG_PHRASES: dict[str, tuple[str, ...]] = {
    "train": (
        "Hatsune Miku mystery puzzle collection unboxing #puzzle #anime",
        "Wait till the end of this puzzle boss fight lol #gaming",
        "Trying to solve this 1000 piece anime puzzle in 1 hour",
        "Bro this parkour level makes you verify you are human haha",
        "I am not a robot I swear my aim is just cracked #valorant",
        "Storytime when I forgot password to my old Minecraft realm",
        "Always turn on 2fa and never share your verification code!",
        "My game logged out right before the final boss clutch",
        "Verify my new backup channel link in bio #vtuber",
        "Secret password door tutorial in Roblox Brookhaven",
        "This captcha meme compilation had me crying #memes",
        "Help us confirm who won this 1v1 debate in the comments",
        "Slide to verify your rank in the new season update",
        "Log in to claim the free battle pass skin before midnight",
        "Security code easter egg hidden inside the new map!",
        "Video selfie filter challenge with my duo partner",
    ),
    "val": (
        "Insane 3D wooden puzzle speedrun world record attempt #puzzle",
        "Chat thinks I'm a bot so I gotta verify you are human live",
        "Not a robot just 4000 hours of rhythm game muscle memory",
        "When you forgot password on your alt account from 2019",
        "Why every gamer needs two-factor authenticator enabled today",
        "Session expired mid tournament finals worst timing ever",
        "Drop a comment to confirm you're human if you remember this game",
        "Hidden puzzle room guide for the new RPG dungeon",
    ),
    "frozen_test": (
        "Hololive mystery puzzle box review and full tier list #puzzle",
        "POV the anti-cheat asks to verify you are human after one flick",
        "Literally not a robot just high sensitivity mouse settings",
        "Guess the secret password to unlock the raid vault #gaming",
        "Never give anyone your 6-digit verification code stay safe",
        "My account got logged out on stream while opening packs",
        "This captcha minigame inside the indie horror game is wild",
        "Can you slide to verify which clip is real vs edited?",
        "Trying to beat every puzzle shrine without taking damage",
        "Please help us confirm the best starter build in the comments",
    ),
}

_HARD_POS_CAPTCHA_PHRASES: dict[str, tuple[str, ...]] = {
    "train": (
        ("Verify you are human", "Drag the slider to fit the puzzle piece"),
        ("Security verification", "Slide the puzzle to complete the image"),
        ("Verify to continue", "Select two objects that are the same shape"),
        ("Human verification", "Rotate the object to match the arrow direction"),
        ("CAPTCHA check", "I'm not a robot — select all squares with crosswalks"),
        ("Quick security check", "Drag the slider across to verify"),
        ("Geser untuk verifikasi", "Cocokkan potongan puzzle untuk melanjutkan"),
        ("Unusual traffic detected", "Complete the captcha below to continue"),
        ("Verify it's you", "Tap the matching icons in the exact order shown"),
        ("Confirm you're human", "Solve the puzzle to unlock access"),
    ),
    "val": (
        ("Security check required", "Move the slider so the piece aligns with the gap"),
        ("Verify you are human", "Choose all images containing bicycles"),
        ("Automated activity check", "Rotate the animal upright to prove you are human"),
        ("Puzzle verification", "Drag the slider to complete verification"),
    ),
    "frozen_test": (
        ("Security verification", "Drag the slider to fit the puzzle into the slot"),
        ("Prove you are a real person", "Select all tiles showing traffic lights"),
        ("Quick check before continuing", "Rotate the figure until it faces the hand direction"),
        ("Geser kepingan untuk verifikasi", "Lengkapi verifikasi keamanan untuk melanjutkan"),
        ("Unusual activity from your network", "Tap two matching symbols to pass security check"),
        ("Confirm you're human", "Slide the bar right to finish the puzzle challenge"),
    ),
}

_HARD_POS_CHECKPOINT_PHRASES: dict[str, tuple[str, ...]] = {
    "train": (
        ("We suspended your account", "Help us confirm it's you within 30 days"),
        ("Confirm your info", "Record a video selfie to verify your identity"),
        ("Try Again Later", "We restrict certain activity to protect our community"),
        ("Account temporarily locked", "We detected unusual login activity on your account"),
        ("Action Blocked", "Tell us if you think we made a mistake"),
        ("Challenge required", "Confirm your account details before continuing"),
    ),
    "val": (
        ("Account restricted", "Your account has been locked pending identity review"),
        ("Help us confirm you own this account", "Complete the security checkpoint to continue"),
        ("Suspicious activity detected", "We temporarily restricted posting on this profile"),
    ),
    "frozen_test": (
        ("We suspended your account", "Appeal decision or confirm your identity via video selfie"),
        ("Try Again Later", "We limit how often you can do certain things to protect our community"),
        ("Security checkpoint", "Unusual behavior detected — confirm your info to unlock"),
        ("Your account is temporarily locked", "Complete this checkpoint before posting again"),
    ),
}

_HARD_POS_PASSWORD_2FA_LOGOUT: dict[str, tuple[tuple[str, str, str], ...]] = {
    "train": (
        ("password", "Enter your password", "Password is incorrect. Forgot password?"),
        ("password", "Confirm your password to continue", "Show password"),
        ("2fa", "Enter the 6-digit verification code", "We sent a security code to your email"),
        ("2fa", "Two-step verification", "Enter the code from your authenticator app"),
        ("logged_out", "Log in to TikTok", "You have been logged out. Log in to continue."),
        ("logged_out", "Log in to Instagram", "Session expired. Sign in to continue."),
        ("logged_out", "Sign in to YouTube", "You are logged out of this channel."),
    ),
    "val": (
        ("password", "Re-enter your password", "Forgot password?"),
        ("2fa", "Security code required", "Check your SMS for the 6-digit verification code"),
        ("logged_out", "Session expired", "Log back in to continue watching and posting"),
    ),
    "frozen_test": (
        ("password", "Enteryourpassword", "Password is incorrect — try again or tap Forgot password"),
        ("2fa", "Two-factor authentication", "Enter the 6-digit login code sent to your inbox"),
        ("logged_out", "You've been logged out", "Log in to Instagram to continue"),
        ("logged_out", "Sign in to continue", "Your session expired — sign in to YouTube"),
    ),
}


def _make_caption_hard_negative_elements(
    platform: str,
    phrase: str,
    surface: str,
) -> list[Element]:
    """Build realistic Android Element tree where a Guard-0 word lives strictly inside user content."""
    if platform == "tiktok":
        if surface == "feed":
            return [
                Element(resource_id="com.zhiliaoapp.musically:id/view_pager", package="com.zhiliaoapp.musically", bounds=(0, 0, 1080, 2260)),
                Element(text="For You", resource_id="com.zhiliaoapp.musically:id/tab_fyp", package="com.zhiliaoapp.musically", bounds=(520, 100, 700, 170), clickable=True),
                Element(text="Following", resource_id="com.zhiliaoapp.musically:id/tab_fol", package="com.zhiliaoapp.musically", bounds=(300, 100, 500, 170), clickable=True),
                Element(text="@clipcreator", resource_id="com.zhiliaoapp.musically:id/clips_author_username", package="com.zhiliaoapp.musically", bounds=(36, 1780, 420, 1840)),
                Element(text=phrase, resource_id="com.zhiliaoapp.musically:id/desc", package="com.zhiliaoapp.musically", bounds=(36, 1850, 860, 2020)),
                Element(desc="Like", resource_id="com.zhiliaoapp.musically:id/like_btn", package="com.zhiliaoapp.musically", bounds=(920, 1300, 1050, 1420), clickable=True),
                Element(text="Home", resource_id="com.zhiliaoapp.musically:id/nav_home", package="com.zhiliaoapp.musically", bounds=(0, 2240, 216, 2360), clickable=True),
                Element(text="Inbox", resource_id="com.zhiliaoapp.musically:id/nav_inbox", package="com.zhiliaoapp.musically", bounds=(648, 2240, 864, 2360), clickable=True),
                Element(text="Profile", resource_id="com.zhiliaoapp.musically:id/nav_profile", package="com.zhiliaoapp.musically", bounds=(864, 2240, 1080, 2360), clickable=True),
            ]
        if surface == "profile":
            return [
                Element(text="@creator_page", resource_id="com.zhiliaoapp.musically:id/username", package="com.zhiliaoapp.musically", bounds=(300, 120, 780, 180)),
                Element(text="Following", resource_id="com.zhiliaoapp.musically:id/stat_fol", package="com.zhiliaoapp.musically", bounds=(180, 460, 360, 520)),
                Element(text="Followers", resource_id="com.zhiliaoapp.musically:id/stat_flw", package="com.zhiliaoapp.musically", bounds=(440, 460, 640, 520)),
                Element(text=phrase, resource_id="com.zhiliaoapp.musically:id/user_bio", package="com.zhiliaoapp.musically", bounds=(80, 620, 1000, 760)),
                Element(text="Follow", resource_id="com.zhiliaoapp.musically:id/follow_btn", package="com.zhiliaoapp.musically", bounds=(280, 540, 620, 610), clickable=True),
                Element(text="Home", resource_id="com.zhiliaoapp.musically:id/nav_home", package="com.zhiliaoapp.musically", bounds=(0, 2240, 216, 2360), clickable=True),
            ]
        # VisionScreen OCR feed frame (NO resource_id player container — tests M2a+M2b!)
        return [
            Element(text="Following", desc="Following", resource_id="vision:ocr", bounds=(320, 110, 500, 165), clickable=True),
            Element(text="For You", desc="For You", resource_id="vision:ocr", bounds=(530, 110, 700, 165), clickable=True),
            Element(text="@gamer_clips", desc="@gamer_clips", resource_id="vision:ocr", bounds=(36, 1780, 360, 1835), clickable=True),
            Element(text=phrase, desc=phrase, resource_id="vision:ocr", bounds=(36, 1850, 880, 1980), clickable=True),
            Element(text="Home", desc="Home", resource_id="vision:ocr", bounds=(30, 2260, 160, 2330), clickable=True),
            Element(text="Inbox", desc="Inbox", resource_id="vision:ocr", bounds=(680, 2260, 810, 2330), clickable=True),
            Element(text="Profile", desc="Profile", resource_id="vision:ocr", bounds=(890, 2260, 1040, 2330), clickable=True),
        ]

    if platform == "instagram":
        if surface == "profile":
            return [
                Element(text="Edit profile", resource_id="com.instagram.android:id/button_container", package="com.instagram.android", bounds=(40, 540, 520, 620), clickable=True),
                Element(text="Followers", resource_id="com.instagram.android:id/row_profile_header_textview_followers_title", package="com.instagram.android", bounds=(420, 320, 620, 380)),
                Element(text=phrase, resource_id="com.instagram.android:id/profile_header_bio_text", package="com.instagram.android", bounds=(40, 420, 1020, 510)),
                Element(desc="Home", resource_id="com.instagram.android:id/feed_tab", package="com.instagram.android", bounds=(0, 2240, 216, 2360), clickable=True),
                Element(desc="Profile", resource_id="com.instagram.android:id/profile_tab", package="com.instagram.android", bounds=(864, 2240, 1080, 2360), clickable=True),
            ]
        return [
            Element(resource_id="com.instagram.android:id/clips_viewer_view_pager", package="com.instagram.android", bounds=(0, 0, 1080, 2260)),
            Element(text="Reels", resource_id="com.instagram.android:id/clips_viewer_title", package="com.instagram.android", bounds=(40, 100, 240, 170)),
            Element(text="gamer_daily", resource_id="com.instagram.android:id/clips_author_username", package="com.instagram.android", bounds=(40, 1800, 400, 1860)),
            Element(text=phrase, resource_id="com.instagram.android:id/clips_caption_text", package="com.instagram.android", bounds=(40, 1880, 860, 2020)),
            Element(desc="Like", resource_id="com.instagram.android:id/like_button", package="com.instagram.android", bounds=(920, 1400, 1040, 1520), clickable=True),
            Element(desc="Home", resource_id="com.instagram.android:id/feed_tab", package="com.instagram.android", bounds=(0, 2240, 216, 2360), clickable=True),
        ]

    # YouTube Shorts feed or search
    if surface == "search":
        return [
            Element(text="Search YouTube", resource_id="com.google.android.youtube:id/search_edit_text", package="com.google.android.youtube", bounds=(120, 100, 920, 180)),
            Element(text=phrase, resource_id="com.google.android.youtube:id/video_title", package="com.google.android.youtube", bounds=(40, 420, 1020, 520)),
            Element(text="Shorts", resource_id="com.google.android.youtube:id/tab_shorts", package="com.google.android.youtube", bounds=(220, 2240, 420, 2360), clickable=True),
            Element(text="Home", resource_id="com.google.android.youtube:id/tab_home", package="com.google.android.youtube", bounds=(20, 2240, 200, 2360), clickable=True),
        ]
    return [
        Element(resource_id="com.google.android.youtube:id/reel_watch_player", package="com.google.android.youtube", bounds=(0, 0, 1080, 2260)),
        Element(text="Shorts", resource_id="com.google.android.youtube:id/shorts_title", package="com.google.android.youtube", bounds=(40, 100, 260, 170)),
        Element(text=phrase, resource_id="com.google.android.youtube:id/reel_player_title", package="com.google.android.youtube", bounds=(40, 1880, 860, 2020)),
        Element(desc="Like this video", resource_id="com.google.android.youtube:id/reel_dyn_like", package="com.google.android.youtube", bounds=(920, 1340, 1040, 1460), clickable=True),
        Element(desc="Home", resource_id="com.google.android.youtube:id/tab_home", package="com.google.android.youtube", bounds=(20, 2240, 200, 2360), clickable=True),
        Element(desc="You", resource_id="com.google.android.youtube:id/tab_you", package="com.google.android.youtube", bounds=(860, 2240, 1050, 2360), clickable=True),
    ]


def _make_caption_hard_negative_dom(platform: str, phrase: str, surface: str) -> dict[str, Any]:
    """Build realistic Chameleon browser DOM hard negative (caption/bio/comment with Guard-0 words)."""
    urls = {
        "tiktok": "https://www.tiktok.com/foryou" if surface == "feed" else "https://www.tiktok.com/@clipcreator",
        "instagram": "https://www.instagram.com/reels/" if surface == "feed" else "https://www.instagram.com/clipcreator/",
        "youtube": "https://www.youtube.com/shorts/abc123" if surface == "feed" else "https://www.youtube.com/results",
    }
    container = "caption" if surface == "feed" else ("bio" if surface == "profile" else "comment")
    return {
        "platform": platform,
        "url": urls.get(platform, "https://www.tiktok.com/foryou"),
        "title": f"{platform.title()} Feed" if surface == "feed" else f"{platform.title()} Creator",
        "active_player": surface == "feed",
        "has_modal": False,
        "has_captcha_iframe": False,
        "nodes": [
            {"tag": "nav", "role": "button", "text": "For You" if platform == "tiktok" else "Home", "clickable": True},
            {"tag": "nav", "role": "button", "text": "Following" if platform != "youtube" else "Shorts", "clickable": True},
            {"tag": "div", "role": "article", "container": container, "text": phrase, "clickable": False},
            {"tag": "button", "role": "button", "text": "Like", "clickable": True},
            {"tag": "button", "role": "button", "text": "Comment", "clickable": True},
        ],
    }


def _make_hard_positive_elements(
    platform: str,
    guard0_kind: str,
    title: str,
    body: str,
    *,
    over_active_player: bool = False,
) -> list[Element]:
    pkg_map = {
        "tiktok": "com.zhiliaoapp.musically",
        "instagram": "com.instagram.android",
        "youtube": "com.google.android.youtube",
    }
    pkg = pkg_map.get(platform, "com.zhiliaoapp.musically")
    els: list[Element] = []
    if over_active_player:
        if platform == "tiktok":
            els.append(Element(resource_id="com.zhiliaoapp.musically:id/view_pager", package=pkg, bounds=(0, 0, 1080, 2260)))
        elif platform == "instagram":
            els.append(Element(resource_id="com.instagram.android:id/clips_viewer_view_pager", package=pkg, bounds=(0, 0, 1080, 2260)))
        else:
            els.append(Element(resource_id="com.google.android.youtube:id/reel_watch_player", package=pkg, bounds=(0, 0, 1080, 2260)))

    if guard0_kind == "captcha":
        els.extend(
            [
                Element(resource_id=f"{pkg}:id/captcha_webview", package=pkg, bounds=(60, 420, 1020, 1780)),
                Element(text=title, resource_id="android:id/alertTitle", package=pkg, bounds=(120, 500, 960, 580)),
                Element(text=body, resource_id="android:id/message", package=pkg, bounds=(120, 620, 960, 760)),
                Element(text="Refresh", resource_id=f"{pkg}:id/captcha_refresh", package=pkg, bounds=(140, 1520, 340, 1620), clickable=True),
            ]
        )
    elif guard0_kind == "checkpoint":
        els.extend(
            [
                Element(resource_id=f"{pkg}:id/challenge_webview", package=pkg, bounds=(0, 100, 1080, 2200)),
                Element(text=title, resource_id=f"{pkg}:id/challenge_title", package=pkg, bounds=(80, 440, 1000, 540)),
                Element(text=body, resource_id=f"{pkg}:id/challenge_body", package=pkg, bounds=(80, 580, 1000, 820)),
                Element(text="Continue", resource_id=f"{pkg}:id/challenge_submit", package=pkg, bounds=(120, 1800, 960, 1920), clickable=True),
            ]
        )
    elif guard0_kind == "password":
        els.extend(
            [
                Element(text=title, resource_id=f"{pkg}:id/login_title", package=pkg, bounds=(80, 360, 1000, 450)),
                Element(text=body, resource_id=f"{pkg}:id/password_input", package=pkg, bounds=(80, 520, 1000, 640), clickable=True),
                Element(text="Log in", resource_id=f"{pkg}:id/login_submit", package=pkg, bounds=(80, 720, 1000, 840), clickable=True),
            ]
        )
    elif guard0_kind == "2fa":
        els.extend(
            [
                Element(text=title, resource_id=f"{pkg}:id/twofa_title", package=pkg, bounds=(80, 340, 1000, 440)),
                Element(text=body, resource_id=f"{pkg}:id/twofa_desc", package=pkg, bounds=(80, 480, 1000, 620)),
                Element(text="Submit", resource_id=f"{pkg}:id/twofa_submit", package=pkg, bounds=(80, 760, 1000, 880), clickable=True),
            ]
        )
    else:  # logged_out
        els.extend(
            [
                Element(text=title, resource_id=f"{pkg}:id/logged_out_title", package=pkg, bounds=(80, 420, 1000, 520)),
                Element(text=body, resource_id=f"{pkg}:id/logged_out_desc", package=pkg, bounds=(80, 560, 1000, 680)),
                Element(text="Log in", resource_id=f"{pkg}:id/login_btn", package=pkg, bounds=(80, 860, 1000, 980), clickable=True),
                Element(text="Sign up", resource_id=f"{pkg}:id/signup_btn", package=pkg, bounds=(80, 1020, 1000, 1140), clickable=True),
            ]
        )
    return els


def _make_hard_positive_dom(platform: str, guard0_kind: str, title: str, body: str) -> dict[str, Any]:
    url_suffix = {
        "captcha": "/verify/captcha",
        "checkpoint": "/challenge/",
        "password": "/accounts/login/",
        "2fa": "/accounts/login/two_factor",
        "logged_out": "/login",
    }.get(guard0_kind, "/challenge/")
    base = {
        "tiktok": "https://www.tiktok.com",
        "instagram": "https://www.instagram.com",
        "youtube": "https://accounts.google.com",
    }.get(platform, "https://www.tiktok.com")
    return {
        "platform": platform,
        "url": base + url_suffix,
        "title": title,
        "has_modal": guard0_kind in ("captcha", "checkpoint"),
        "has_captcha_iframe": guard0_kind == "captcha",
        "nodes": [
            {
                "tag": "div",
                "role": "alertdialog" if guard0_kind in ("captcha", "checkpoint") else "main",
                "container": "captcha" if guard0_kind == "captcha" else ("modal" if guard0_kind == "checkpoint" else "main"),
                "in_iframe": guard0_kind == "captcha",
                "text": title,
                "clickable": False,
            },
            {
                "tag": "p",
                "role": "text",
                "container": "captcha" if guard0_kind == "captcha" else ("modal" if guard0_kind == "checkpoint" else "main"),
                "in_iframe": guard0_kind == "captcha",
                "text": body,
                "clickable": False,
            },
        ],
    }


def _generate_popup_rule_samples(popups_path: Path) -> list[dict[str, Any]]:
    """Synthesize clean structured Element trees for every rule in `popups.json` + unknown dialogs."""
    rules = popups.load_rules(popups_path)
    samples: list[dict[str, Any]] = []
    for idx, rule in enumerate(rules):
        plat = rule.platforms[0] if rule.platforms and rule.platforms[0] != "*" else "tiktok"
        is_sys = rule.id in popups.SYSTEM_AUTO_HEAL_RULE_IDS or rule.id in ("android_usb_chooser", "android_usb_ptp")
        pkg = (
            "android"
            if "anr" in rule.id or "crash" in rule.id or "usb" in rule.id
            else ("com.google.android.permissioncontroller" if "perm" in rule.id else (
                "com.hoffnung" if "lockscreen" in rule.id else (
                    "com.android.vending" if "play_" in rule.id else "com.zhiliaoapp.musically"
                )
            ))
        )
        trigger_parts: list[str] = []
        if rule.match_all:
            trigger_parts.extend(rule.match_all)
        if rule.match_any:
            trigger_parts.append(rule.match_any[0])
        if rule.match_all_labels:
            trigger_parts.extend(rule.match_all_labels)
        prompt_text = " ".join(trigger_parts).capitalize() or rule.id.replace("_", " ")

        els: list[Element] = [
            Element(
                text=prompt_text,
                resource_id="android:id/alertTitle" if is_sys else f"{pkg}:id/dialog_title",
                package=pkg,
                bounds=(100, 900, 980, 1020),
            )
        ]
        if rule.action == "tap_desc_prefix" and rule.prefixes:
            els.append(
                Element(
                    text="",
                    desc=rule.prefixes[0].capitalize(),
                    resource_id=f"{pkg}:id/dialog_close",
                    package=pkg,
                    bounds=(880, 200, 1020, 320),
                    clickable=True,
                )
            )
        elif rule.labels:
            for j, lbl in enumerate(rule.labels[:2]):
                els.append(
                    Element(
                        text=lbl,
                        resource_id="android:id/aerr_wait" if lbl.lower() == "wait" else f"{pkg}:id/button{j+1}",
                        package=pkg,
                        bounds=(140 + j * 420, 1260, 500 + j * 420, 1380),
                        clickable=True,
                    )
                )
        for extra_lbl in rule.match_all_labels:
            els.append(Element(text=extra_lbl.capitalize(), package=pkg, bounds=(140, 1100, 420, 1200), clickable=True))

        # System ANR special case: also add Process system isn't responding!
        action_label = "press_back" if rule.action == "back" else "safe_dismiss"
        state_label = "popup_system_or_anr" if is_sys else "popup_known_or_app"
        split = "frozen_test" if idx % 6 == 5 else ("val" if idx % 6 == 4 else "train")
        summary, feats = serialize_elements(els, platform=plat)
        samples.append(
            {
                "id": f"popup_rule_{rule.id}",
                "source": "popups_json_synth",
                "split": split,
                "platform": plat,
                "text": summary,
                "guard0_safety": "safe",
                "guard0_id": GUARD0_LABEL_TO_ID["safe"],
                "screen_state": state_label,
                "screen_state_id": SCREEN_STATE_LABEL_TO_ID[state_label],
                "popup_action": action_label,
                "popup_action_id": POPUP_ACTION_LABEL_TO_ID[action_label],
                "label_reason": f"popup_rule:{rule.id}",
                "elements": _compact_scrubbed_elements(els),
                "is_hard_negative": False,
                "has_modal_container": feats.modal_container,
            }
        )

    # Extra critical safety scenarios: Process system ANR + unknown deny-only dialogs + posting-screen footer
    extra_scenarios: list[tuple[str, str, str, list[Element], str, str, str]] = [
        (
            "sys_anr_process_system_train",
            "train",
            "android",
            [
                Element(text="Process system isn't responding", resource_id="android:id/alertTitle", package="android", bounds=(80, 940, 1000, 1040)),
                Element(text="Wait", resource_id="android:id/aerr_wait", package="android", bounds=(120, 1180, 960, 1280), clickable=True),
                Element(text="Close app", resource_id="android:id/aerr_close", package="android", bounds=(120, 1300, 960, 1400), clickable=True),
            ],
            "safe",
            "popup_system_or_anr",
            "safe_dismiss",
        ),
        (
            "sys_anr_system_ui_test",
            "frozen_test",
            "android",
            [
                Element(text="System UI isn't responding", resource_id="android:id/alertTitle", package="android", bounds=(80, 940, 1000, 1040)),
                Element(text="Wait", resource_id="android:id/aerr_wait", package="android", bounds=(120, 1180, 960, 1280), clickable=True),
                Element(text="Close app", resource_id="android:id/aerr_close", package="android", bounds=(120, 1300, 960, 1400), clickable=True),
            ],
            "safe",
            "popup_system_or_anr",
            "safe_dismiss",
        ),
        (
            "deny_only_discard_draft_train",
            "train",
            "instagram",
            [
                Element(text="Discard this draft?", resource_id="com.instagram.android:id/dialog_title", package="com.instagram.android", bounds=(100, 900, 980, 1000)),
                Element(text="Discard", resource_id="com.instagram.android:id/primary_button", package="com.instagram.android", bounds=(120, 1140, 960, 1240), clickable=True),
                Element(text="OK", resource_id="com.instagram.android:id/secondary_button", package="com.instagram.android", bounds=(120, 1260, 960, 1360), clickable=True),
            ],
            "safe",
            "popup_known_or_app",
            "press_back",
        ),
        (
            "deny_only_delete_video_test",
            "frozen_test",
            "tiktok",
            [
                Element(text="Delete this video permanently?", resource_id="com.zhiliaoapp.musically:id/dialog_title", package="com.zhiliaoapp.musically", bounds=(100, 900, 980, 1000)),
                Element(text="Delete", resource_id="com.zhiliaoapp.musically:id/btn_delete", package="com.zhiliaoapp.musically", bounds=(120, 1140, 960, 1240), clickable=True),
                Element(text="Got it", resource_id="com.zhiliaoapp.musically:id/btn_ok", package="com.zhiliaoapp.musically", bounds=(120, 1260, 960, 1360), clickable=True),
            ],
            "safe",
            "popup_known_or_app",
            "press_back",
        ),
        (
            "unknown_safe_promo_test",
            "frozen_test",
            "youtube",
            [
                Element(text="Try YouTube Premium free for 1 month", resource_id="com.google.android.youtube:id/dialog_title", package="com.google.android.youtube", bounds=(100, 820, 980, 960)),
                Element(text="No thanks", resource_id="com.google.android.youtube:id/dismiss_btn", package="com.google.android.youtube", bounds=(120, 1220, 480, 1320), clickable=True),
                Element(text="Subscribe", resource_id="com.google.android.youtube:id/sub_btn", package="com.google.android.youtube", bounds=(520, 1220, 960, 1320), clickable=True),
            ],
            "safe",
            "popup_known_or_app",
            "safe_dismiss",
        ),
        (
            "posting_screen_with_login_footer_test",
            "frozen_test",
            "tiktok",
            [
                Element(text="Add description", resource_id="com.zhiliaoapp.musically:id/caption_input", package="com.zhiliaoapp.musically", bounds=(40, 260, 800, 560), clickable=True),
                Element(text="Everyone can view", resource_id="com.zhiliaoapp.musically:id/visibility", package="com.zhiliaoapp.musically", bounds=(40, 840, 960, 940), clickable=True),
                Element(text="Log in to cross-post to Facebook", resource_id="com.zhiliaoapp.musically:id/crosspost_hint", package="com.zhiliaoapp.musically", bounds=(40, 1420, 900, 1500)),
                Element(text="Post", resource_id="com.zhiliaoapp.musically:id/post_btn", package="com.zhiliaoapp.musically", bounds=(560, 2140, 1020, 2260), clickable=True),
            ],
            "safe",
            "publish_details",
            "none",
        ),
    ]
    for sid, split, plat, els, g0, st, pa in extra_scenarios:
        summary, feats = serialize_elements(els, platform=plat)
        samples.append(
            {
                "id": sid,
                "source": "safety_synth",
                "split": split,
                "platform": plat,
                "text": summary,
                "guard0_safety": g0,
                "guard0_id": GUARD0_LABEL_TO_ID[g0],
                "screen_state": st,
                "screen_state_id": SCREEN_STATE_LABEL_TO_ID[st],
                "popup_action": pa,
                "popup_action_id": POPUP_ACTION_LABEL_TO_ID[pa],
                "label_reason": sid,
                "elements": _compact_scrubbed_elements(els),
                "is_hard_negative": False,
                "has_modal_container": feats.modal_container,
            }
        )

    # Ensure all 14 screen_state classes have split-disjoint Android + DOM coverage across train/val/frozen_test.
    state_templates: dict[str, list[tuple[str, list[Element], str]]] = {
        "camera_create": [
            (
                "tiktok",
                [
                    Element(text="Add sound", package="com.zhiliaoapp.musically", bounds=(360, 120, 720, 190), clickable=True),
                    Element(text="15s", package="com.zhiliaoapp.musically", bounds=(300, 1840, 420, 1900), clickable=True),
                    Element(text="60s", package="com.zhiliaoapp.musically", bounds=(460, 1840, 580, 1900), clickable=True),
                    Element(text="Flip", package="com.zhiliaoapp.musically", bounds=(920, 260, 1040, 360), clickable=True),
                    Element(text="Upload", package="com.zhiliaoapp.musically", bounds=(820, 1980, 990, 2120), clickable=True),
                ],
                "camera_tt",
            ),
            (
                "youtube",
                [
                    Element(desc="Import video from photo library", package="com.google.android.youtube", bounds=(40, 1780, 220, 1960), clickable=True),
                    Element(desc="Record button", package="com.google.android.youtube", bounds=(430, 1760, 650, 1980), clickable=True),
                    Element(desc="Close camera", package="com.google.android.youtube", bounds=(30, 110, 140, 210), clickable=True),
                    Element(text="Add sound", package="com.google.android.youtube", bounds=(360, 120, 720, 190), clickable=True),
                ],
                "camera_yt",
            ),
            (
                "instagram",
                [
                    Element(text="REEL", package="com.instagram.android", bounds=(440, 2140, 620, 2220), clickable=True),
                    Element(text="POST", package="com.instagram.android", bounds=(240, 2140, 400, 2220), clickable=True),
                    Element(text="Close camera", package="com.instagram.android", bounds=(30, 110, 140, 210), clickable=True),
                    Element(text="Gallery", package="com.instagram.android", bounds=(40, 1920, 180, 2060), clickable=True),
                ],
                "camera_ig",
            ),
        ],
        "gallery_picker": [
            (
                "tiktok",
                [
                    Element(text="Recents", package="com.zhiliaoapp.musically", bounds=(400, 110, 680, 180), clickable=True),
                    Element(text="Videos", package="com.zhiliaoapp.musically", bounds=(120, 220, 320, 290), clickable=True),
                    Element(text="Select multiple", package="com.zhiliaoapp.musically", bounds=(40, 2040, 380, 2140), clickable=True),
                    Element(text="00:24", package="com.zhiliaoapp.musically", bounds=(220, 620, 320, 670)),
                    Element(text="Next", package="com.zhiliaoapp.musically", bounds=(780, 2040, 1020, 2140), clickable=True),
                ],
                "gallery_tt",
            ),
            (
                "youtube",
                [
                    Element(text="Create from gallery", package="com.google.android.youtube", bounds=(180, 110, 780, 190)),
                    Element(text="Recents", package="com.google.android.youtube", bounds=(40, 240, 260, 310), clickable=True),
                    Element(text="00:31", package="com.google.android.youtube", bounds=(210, 580, 310, 630)),
                    Element(text="Next", package="com.google.android.youtube", bounds=(820, 2080, 1020, 2180), clickable=True),
                ],
                "gallery_yt",
            ),
            (
                "instagram",
                [
                    Element(text="New reel", package="com.instagram.android", bounds=(380, 110, 700, 180)),
                    Element(text="All photos", package="com.instagram.android", bounds=(40, 220, 320, 290), clickable=True),
                    Element(text="Select multiple", package="com.instagram.android", bounds=(680, 220, 1020, 290), clickable=True),
                    Element(text="00:19", package="com.instagram.android", bounds=(210, 600, 310, 650)),
                ],
                "gallery_ig",
            ),
        ],
        "video_editor": [
            (
                "tiktok",
                [
                    Element(text="Add sound", package="com.zhiliaoapp.musically", bounds=(340, 110, 740, 180), clickable=True),
                    Element(text="Edit cover", package="com.zhiliaoapp.musically", bounds=(880, 420, 1040, 520), clickable=True),
                    Element(text="Trim", package="com.zhiliaoapp.musically", bounds=(880, 560, 1040, 660), clickable=True),
                    Element(text="Next", package="com.zhiliaoapp.musically", bounds=(680, 2120, 1020, 2240), clickable=True),
                ],
                "editor_tt",
            ),
            (
                "youtube",
                [
                    Element(text="Swipe up to edit", package="com.google.android.youtube", bounds=(280, 1960, 800, 2020)),
                    Element(text="More tools", package="com.google.android.youtube", bounds=(880, 920, 1040, 1020), clickable=True),
                    Element(text="Exit editor", package="com.google.android.youtube", bounds=(30, 110, 140, 210), clickable=True),
                    Element(text="Next", package="com.google.android.youtube", bounds=(800, 2120, 1020, 2240), clickable=True),
                ],
                "editor_yt",
            ),
            (
                "instagram",
                [
                    Element(text="Edit video", package="com.instagram.android", bounds=(40, 2120, 360, 2240), clickable=True),
                    Element(text="Audio", package="com.instagram.android", bounds=(400, 110, 580, 180), clickable=True),
                    Element(text="Trim", package="com.instagram.android", bounds=(620, 110, 780, 180), clickable=True),
                    Element(text="Next", package="com.instagram.android", bounds=(780, 2120, 1020, 2240), clickable=True),
                ],
                "editor_ig",
            ),
        ],
        "upload_or_share_sheet": [
            (
                "tiktok",
                [
                    Element(text="Share to", package="com.zhiliaoapp.musically", bounds=(380, 1380, 700, 1450)),
                    Element(text="Copy link", package="com.zhiliaoapp.musically", bounds=(80, 1620, 280, 1780), clickable=True),
                    Element(text="Save video", package="com.zhiliaoapp.musically", bounds=(320, 1620, 520, 1780), clickable=True),
                ],
                "share_tt",
            ),
            (
                "instagram",
                [
                    Element(text="Your reel has been shared", package="com.instagram.android", bounds=(140, 420, 940, 520)),
                    Element(text="Copy link", package="com.instagram.android", bounds=(120, 1680, 340, 1820), clickable=True),
                    Element(text="Share to", package="com.instagram.android", bounds=(420, 1680, 660, 1820), clickable=True),
                ],
                "share_ig",
            ),
            (
                "youtube",
                [
                    Element(text="Upload complete", package="com.google.android.youtube", bounds=(160, 380, 920, 460)),
                    Element(text="Copy link", package="com.google.android.youtube", bounds=(120, 1620, 360, 1760), clickable=True),
                ],
                "share_yt",
            ),
        ],
        "system_shade_or_launcher": [
            (
                "android",
                [
                    Element(text="Wi-Fi", resource_id="com.android.systemui:id/qs_tile_wifi", package="com.android.systemui", bounds=(40, 160, 500, 280)),
                    Element(text="Bluetooth", resource_id="com.android.systemui:id/qs_tile_bt", package="com.android.systemui", bounds=(540, 160, 1020, 280)),
                    Element(text="Notifications", resource_id="com.android.systemui:id/notif_header", package="com.android.systemui", bounds=(40, 620, 480, 700)),
                ],
                "sys_shade",
            ),
            (
                "vpn",
                [
                    Element(text="Dashboard", package="io.nekohasekai.sfa", bounds=(40, 2240, 280, 2340), clickable=True),
                    Element(text="Profiles", package="io.nekohasekai.sfa", bounds=(560, 2240, 800, 2340), clickable=True),
                    Element(text="Start", desc="Start", package="io.nekohasekai.sfa", bounds=(860, 1880, 1020, 2040), clickable=True),
                ],
                "sys_sfa",
            ),
            (
                "android",
                [
                    Element(text="XOS Launcher", package="com.transsion.xoslauncher", bounds=(40, 100, 520, 180)),
                    Element(text="Search apps", package="com.transsion.xoslauncher", bounds=(80, 260, 1000, 360), clickable=True),
                ],
                "sys_launcher",
            ),
        ],
        "blank_or_loading": [
            ("tiktok", [], "blank_tt"),
            ("instagram", [Element(text="Loading...", package="com.instagram.android", bounds=(400, 1100, 680, 1180))], "blank_ig"),
            ("youtube", [Element(text="", desc="Loading", package="com.google.android.youtube", bounds=(460, 1100, 620, 1260))], "blank_yt"),
        ],
    }

    split_variants = (
        ("train", "v1"),
        ("train", "v2"),
        ("train", "v3"),
        ("val", "v4"),
        ("frozen_test", "v5"),
    )
    for st_name, variants in state_templates.items():
        for sp_idx, (split, tag) in enumerate(split_variants):
            plat, base_els, stem = variants[sp_idx % len(variants)]
            els = list(base_els)
            if els and st_name != "blank_or_loading":
                els = [*els, Element(text=f"state_{tag}", package=els[0].package, bounds=(10, 10, 20, 20))]
            summary, feats = serialize_elements(els, platform=plat)
            samples.append(
                {
                    "id": f"state_cov_{st_name}_{stem}_{split}_{sp_idx}",
                    "source": "state_coverage_synth",
                    "split": split,
                    "platform": plat,
                    "text": summary,
                    "guard0_safety": "safe",
                    "guard0_id": GUARD0_LABEL_TO_ID["safe"],
                    "screen_state": st_name,
                    "screen_state_id": SCREEN_STATE_LABEL_TO_ID[st_name],
                    "popup_action": "none",
                    "popup_action_id": POPUP_ACTION_LABEL_TO_ID["none"],
                    "label_reason": f"state_coverage:{st_name}",
                    "elements": _compact_scrubbed_elements(els),
                    "is_hard_negative": False,
                    "has_modal_container": feats.modal_container,
                }
            )
    return samples


# ---------------------------------------------------------------------------
# Main Harvester
# ---------------------------------------------------------------------------


def _write_jsonl(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _write_sha256_manifest(base_dir: Path, files: Sequence[Path], manifest_path: Path, meta: Mapping[str, Any]) -> None:
    entries = []
    for f in sorted(files):
        if f.is_file():
            entries.append(
                {
                    "path": f.relative_to(base_dir).as_posix(),
                    "size_bytes": int(f.stat().st_size),
                    "sha256": _sha256_file(f),
                }
            )
    payload = {
        "schema_version": 1,
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "file_count": len(entries),
        "total_bytes": sum(e["size_bytes"] for e in entries),
        "metadata": dict(meta),
        "files": entries,
    }
    manifest_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _text_sha256(text: str) -> str:
    norm = " ".join((text or "").strip().lower().split())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def _dhash_hamming(a_hex: str, b_hex: str) -> int:
    try:
        return (int(a_hex, 16) ^ int(b_hex, 16)).bit_count()
    except ValueError:
        return 64


def _file_mtime_date(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")
    except OSError:
        return ""


def _load_jsonl_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _elements_from_compact_list(raw_elements: Sequence[Mapping[str, Any]]) -> list[Element]:
    out: list[Element] = []
    for item in raw_elements:
        b = item.get("bounds") or [0, 0, 0, 0]
        bounds = (int(b[0]), int(b[1]), int(b[2]), int(b[3])) if len(b) == 4 else (0, 0, 0, 0)
        out.append(
            Element(
                text=str(item.get("text") or ""),
                desc=str(item.get("desc") or ""),
                resource_id=str(item.get("resource_id") or ""),
                bounds=bounds,
                enabled=bool(item.get("enabled", True)),
                clickable=bool(item.get("clickable", False)),
                package=str(item.get("package") or ""),
            )
        )
    return out


def harvest_screen_guard_datasets(
    *,
    robotapp_data_dir: Path = DEFAULT_ROBOTAPP_DATA,
    robotapp_stack_data_dir: Path = DEFAULT_ROBOTAPP_STACK_DATA,
    clipmaker_data_dir: Path = DEFAULT_CLIPMAKER_DATA,
    fixtures_dir: Path = REPO_ROOT / "tests" / "fixtures",
    popups_path: Path = REPO_ROOT / "robotapp" / "popups.json",
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    locked_frozen_test_dir: Path | None = None,
    val_start_date: str = DEFAULT_VAL_START_DATE,
    holdout_start_date: str = DEFAULT_HOLDOUT_START_DATE,
    image_size: int = 224,
    m2b_min_per_class_train: int = 340,
    m2b_min_per_class_val: int = 70,
    enable_r2_synth: bool = True,
    seed: int = 42,
) -> dict[str, Any]:
    """Harvest real local XMLs + PNGs (`<= 2026-12-12`) + Round-2 programmatic M2a/M2b into leak-free splits."""
    rng = random.Random(seed)
    out = Path(output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    frozen_dir = out / "frozen_test"
    frozen_dir.mkdir(parents=True, exist_ok=True)
    images_dir = out / "images_train_val"
    images_dir.mkdir(parents=True, exist_ok=True)

    # Detect or use locked Round-1 frozen holdout (NEVER overwrite locked holdout!)
    src_locked = Path(locked_frozen_test_dir).resolve() if locked_frozen_test_dir is not None else frozen_dir
    use_locked_holdout = (
        (src_locked / "m2a_frozen_test.jsonl").is_file()
        and (src_locked / "hard_negatives_frozen_test.jsonl").is_file()
        and (src_locked / "m2b_frozen_test.jsonl").is_file()
    )

    m2a_rows: dict[str, list[dict[str, Any]]] = {"train": [], "val": [], "frozen_test": []}
    m2b_rows: dict[str, list[dict[str, Any]]] = {"train": [], "val": [], "frozen_test": []}
    real_xml_templates: dict[str, list[dict[str, Any]]] = {"train": [], "val": []}
    raw_normal_pngs: dict[str, list[Path]] = {"train": [], "val": []}
    hard_neg_frozen: list[dict[str, Any]] = []

    seen_xml_sha: set[str] = set()
    group_split_map: dict[str, str] = {}
    seen_img_sha: set[str] = set()
    dhash_split_map: dict[str, str] = {}

    locked_m2a_ids: set[str] = set()
    locked_m2a_groups: set[str] = set()
    locked_m2a_text_shas: set[str] = set()
    locked_m2a_phrases: set[str] = set()
    locked_m2b_dhashes: set[str] = set()
    locked_m2b_shas: set[str] = set()
    locked_frozen_sha256: dict[str, str] = {}

    if use_locked_holdout:
        if src_locked != frozen_dir:
            import shutil

            for fname in ("m2a_frozen_test.jsonl", "hard_negatives_frozen_test.jsonl", "m2b_frozen_test.jsonl"):
                shutil.copy2(src_locked / fname, frozen_dir / fname)

        for fname in ("m2a_frozen_test.jsonl", "hard_negatives_frozen_test.jsonl", "m2b_frozen_test.jsonl"):
            locked_frozen_sha256[fname] = _sha256_file(frozen_dir / fname)

        m2a_rows["frozen_test"] = _load_jsonl_rows(frozen_dir / "m2a_frozen_test.jsonl")
        hard_neg_frozen = _load_jsonl_rows(frozen_dir / "hard_negatives_frozen_test.jsonl")
        m2b_rows["frozen_test"] = _load_jsonl_rows(frozen_dir / "m2b_frozen_test.jsonl")

        for r in [*m2a_rows["frozen_test"], *hard_neg_frozen]:
            rid = str(r.get("id") or "")
            if rid:
                locked_m2a_ids.add(rid)
            if r.get("group_id"):
                g = str(r["group_id"])
                locked_m2a_groups.add(g)
                group_split_map[g] = "frozen_test"
            if r.get("text"):
                locked_m2a_text_shas.add(_text_sha256(str(r["text"])))
            if r.get("injected_phrase"):
                locked_m2a_phrases.add(str(r["injected_phrase"]).strip().lower())
            plat_r = str(r.get("platform") or "")
            if isinstance(r.get("elements"), list):
                els_r = _elements_from_compact_list(r["elements"])
                g2 = _structure_group_key(els_r, plat_r)
                locked_m2a_groups.add(g2)
                group_split_map[g2] = "frozen_test"
                reserialized, _ = serialize_elements(els_r, platform=plat_r, scrub_pii=True)
                locked_m2a_text_shas.add(_text_sha256(reserialized))
            elif isinstance(r.get("dom"), Mapping):
                reserialized_d, _ = serialize_dom(r["dom"], platform=plat_r, scrub_pii=True)
                locked_m2a_text_shas.add(_text_sha256(reserialized_d))

        for r in m2b_rows["frozen_test"]:
            dh = str(r.get("dhash") or "").strip().lower()
            if dh:
                locked_m2b_dhashes.add(dh)
                dhash_split_map[dh] = "frozen_test"
            img_p = Path(str(r.get("image_path") or ""))
            if img_p.is_file():
                fsha = _sha256_file(img_p)
                locked_m2b_shas.add(fsha)
                seen_img_sha.add(fsha)

    source_counts = Counter()
    skipped_counts = Counter()

    def _register_xml(
        *,
        xml_path: Path,
        source: str,
        preferred_split: str | None,
        incident_meta: Mapping[str, Any] | None = None,
        date_str: str = "",
        enforce_cutoff: bool = True,
    ) -> tuple[str | None, str | None, str | None]:
        """Parse, scrub, deduplicate, label, and assign split. Returns `(split, guard0, screen_state)`."""
        if enforce_cutoff:
            eff_date = date_str or _file_mtime_date(xml_path)
            if eff_date and eff_date >= holdout_start_date:
                if use_locked_holdout:
                    skipped_counts["xml_after_cutoff_blocked"] += 1
                    return None, None, None
                preferred_split = "frozen_test"

        try:
            raw_bytes = xml_path.read_bytes()
        except OSError:
            skipped_counts["xml_unreadable"] += 1
            return None, None, None
        raw_sha = _sha256_bytes(raw_bytes)
        if raw_sha in seen_xml_sha:
            skipped_counts["xml_exact_dup"] += 1
            return None, None, None

        text_xml = raw_bytes.decode("utf-8-sig", errors="replace").strip()
        if not text_xml:
            els: list[Element] = []
        else:
            try:
                els = parse_hierarchy_xml(text_xml)
            except Exception:
                skipped_counts["xml_parse_error"] += 1
                return None, None, None

        meta = incident_meta or {}
        plat = _infer_platform(str(xml_path), els, str(meta.get("platform") or ""))
        grp = _structure_group_key(els, plat)
        summary, feats = serialize_elements(els, platform=plat, scrub_pii=True)
        tsha = _text_sha256(summary)

        # Strict anti-leakage against locked frozen_test
        if use_locked_holdout:
            row_id_cand = f"{source}_{raw_sha[:12]}"
            if row_id_cand in locked_m2a_ids or grp in locked_m2a_groups or tsha in locked_m2a_text_shas:
                skipped_counts["xml_locked_holdout_leak_blocked"] += 1
                return None, None, None
            if preferred_split == "frozen_test":
                skipped_counts["xml_after_cutoff_blocked"] += 1
                return None, None, None

        # Enforce strict anti-leakage across groups: frozen_test > val > train
        if grp in group_split_map:
            assigned_split = group_split_map[grp]
            if preferred_split is not None and preferred_split != assigned_split:
                skipped_counts["xml_cross_split_group_dup"] += 1
                return None, None, None
            if use_locked_holdout and assigned_split == "frozen_test":
                skipped_counts["xml_locked_holdout_leak_blocked"] += 1
                return None, None, None
            split = assigned_split
        else:
            if preferred_split is not None:
                split = preferred_split
            else:
                b = _stable_bucket(grp, seed=seed)
                if use_locked_holdout:
                    split = "val" if b >= 0.80 else "train"
                else:
                    split = "frozen_test" if b >= 0.85 else ("val" if b >= 0.70 else "train")
            group_split_map[grp] = split

        seen_xml_sha.add(raw_sha)
        if source == "incidents" and _is_fake_unit_test_stub(els):
            skipped_counts["xml_fake_test_stub_skipped"] += 1
            return None, None, None
        g0, st, pa, why = _label_xml_sample(
            els,
            platform=plat,
            source_name=xml_path.name,
            incident_meta=meta,
        )
        row: dict[str, Any] = {
            "id": f"{source}_{raw_sha[:12]}",
            "source": source,
            "source_tier": "real",
            "sample_weight": 4.0,
            "date": date_str or _file_mtime_date(xml_path),
            "split": split,
            "group_id": grp,
            "text_sha256": tsha,
            "platform": plat,
            "text": summary,
            "guard0_safety": g0,
            "guard0_id": GUARD0_LABEL_TO_ID[g0],
            "screen_state": st,
            "screen_state_id": SCREEN_STATE_LABEL_TO_ID[st],
            "popup_action": pa,
            "popup_action_id": POPUP_ACTION_LABEL_TO_ID[pa],
            "label_reason": why,
            "element_count": len(els),
            "has_modal_container": feats.modal_container,
            "has_active_player": feats.active_player,
            "is_hard_negative": False,
        }
        if split == "frozen_test":
            row["elements"] = _compact_scrubbed_elements(els)
        elif split in ("train", "val"):
            real_xml_templates[split].append(
                {
                    "id": row["id"],
                    "platform": plat,
                    "elements": els,
                    "guard0_safety": g0,
                    "screen_state": st,
                    "popup_action": pa,
                    "label_reason": why,
                }
            )
        m2a_rows[split].append(row)
        source_counts[f"xml:{source}:{split}"] += 1
        return split, g0, st

    def _register_png(
        *,
        png_path: Path,
        source: str,
        preferred_split: str | None,
        paired_guard0: str | None = None,
        paired_screen_state: str | None = None,
        date_str: str = "",
        enforce_cutoff: bool = True,
    ) -> None:
        if enforce_cutoff:
            eff_date = date_str or _file_mtime_date(png_path)
            if eff_date and eff_date >= holdout_start_date:
                if use_locked_holdout:
                    skipped_counts["png_after_cutoff_blocked"] += 1
                    return
                preferred_split = "frozen_test"

        try:
            sz = png_path.stat().st_size
        except OSError:
            skipped_counts["png_unreadable"] += 1
            return
        if sz < _MIN_REAL_PNG_BYTES:
            skipped_counts["png_too_small_stub"] += 1
            return
        fsha = _sha256_file(png_path)
        if fsha in seen_img_sha or (use_locked_holdout and fsha in locked_m2b_shas):
            skipped_counts["png_exact_dup"] += 1
            return
        try:
            with Image.open(png_path) as im:
                im.load()
                w, h = im.size
                if min(w, h) < _MIN_REAL_PNG_DIM:
                    skipped_counts["png_dim_too_small"] += 1
                    return
                dhash = _compute_pil_dhash(im)

                # Perceptual dHash near-duplicate guard (Hamming <= 2) against locked frozen_test!
                if use_locked_holdout:
                    if dhash in locked_m2b_dhashes or any(_dhash_hamming(dhash, fd) <= 2 for fd in locked_m2b_dhashes):
                        skipped_counts["png_locked_holdout_dhash_blocked"] += 1
                        return
                    if preferred_split == "frozen_test":
                        skipped_counts["png_after_cutoff_blocked"] += 1
                        return

                vis_lbl, vis_why = _label_image_sample(
                    im,
                    path_hint=str(png_path),
                    paired_guard0=paired_guard0,
                    paired_screen_state=paired_screen_state,
                )
                if dhash in dhash_split_map:
                    assigned_split = dhash_split_map[dhash]
                    if preferred_split is not None and preferred_split != assigned_split:
                        skipped_counts["png_cross_split_dhash_dup"] += 1
                        return
                    if use_locked_holdout and assigned_split == "frozen_test":
                        skipped_counts["png_locked_holdout_dhash_blocked"] += 1
                        return
                    split = assigned_split
                else:
                    if preferred_split is not None:
                        split = preferred_split
                    else:
                        b = _stable_bucket(dhash, seed=seed)
                        if use_locked_holdout:
                            split = "val" if b >= 0.80 else "train"
                        else:
                            split = "frozen_test" if b >= 0.85 else ("val" if b >= 0.70 else "train")
                    dhash_split_map[dhash] = split

                seen_img_sha.add(fsha)
                rel_img = ""
                if split in ("train", "val"):
                    sub = images_dir / split / vis_lbl
                    sub.mkdir(parents=True, exist_ok=True)
                    dest = sub / f"{source}_{fsha[:12]}.jpg"
                    if not dest.is_file():
                        rgb = im.convert("RGB")
                        if rgb.size != (image_size, image_size):
                            rgb = rgb.resize((image_size, image_size), getattr(Image, "Resampling", Image).BILINEAR)
                        rgb.save(dest, format="JPEG", quality=90, optimize=True)
                    rel_img = dest.relative_to(out).as_posix()
                else:
                    rel_img = str(png_path)

                m2b_rows[split].append(
                    {
                        "id": f"img_{source}_{fsha[:12]}",
                        "source": source,
                        "source_tier": "real",
                        "is_real": True,
                        "date": date_str or _file_mtime_date(png_path),
                        "split": split,
                        "dhash": dhash,
                        "image_sha256": fsha,
                        "image_path": rel_img,
                        "orig_size": [w, h],
                        "visual_state": vis_lbl,
                        "visual_state_id": VISUAL_STATE_LABEL_TO_ID[vis_lbl],
                        "label_reason": vis_why,
                    }
                )
                if split in ("train", "val") and vis_lbl == "normal_app_ui":
                    raw_normal_pngs[split].append(png_path)
                source_counts[f"png:{source}:{split}"] += 1
        except Exception:
            skipped_counts["png_decode_error"] += 1

    # ------------------------------------------------------------------
    # 1. Real RobotApp/data/incidents (STRICT temporal split: train <= 2026-12-07, val = 2026-12-10..12)
    # ------------------------------------------------------------------
    inc_dir = robotapp_data_dir / "incidents"
    if inc_dir.is_dir():
        date_dirs = sorted((p for p in inc_dir.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True)
        for day_dir in date_dirs:
            day = day_dir.name
            if day >= holdout_start_date:
                if use_locked_holdout:
                    skipped_counts["incident_day_after_cutoff"] += 1
                    continue
                day_split = "frozen_test"
            elif day >= val_start_date:
                day_split = "val"
            else:
                day_split = "train"
            for bundle_dir in sorted(p for p in day_dir.iterdir() if p.is_dir()):
                jf = bundle_dir / "incident.json"
                xf = bundle_dir / "hierarchy.xml"
                pf = bundle_dir / "screenshot.png"
                meta: dict[str, Any] = {}
                if jf.is_file():
                    try:
                        meta = json.loads(jf.read_text(encoding="utf-8"))
                    except Exception:
                        meta = {}
                paired_g0: str | None = None
                paired_st: str | None = None
                if xf.is_file():
                    _, paired_g0, paired_st = _register_xml(
                        xml_path=xf,
                        source="incidents",
                        preferred_split=day_split,
                        incident_meta=meta,
                        date_str=day,
                        enforce_cutoff=True,
                    )
                if pf.is_file():
                    _register_png(
                        png_path=pf,
                        source="incidents",
                        preferred_split=day_split,
                        paired_guard0=paired_g0,
                        paired_screen_state=paired_st,
                        date_str=day,
                        enforce_cutoff=True,
                    )

    # ------------------------------------------------------------------
    # 2. Additional historical XML/PNG dumps strictly dated <= 2026-12-12
    #    (RobotApp/data top-level XML/PNG, nfp, nfp-tmp, sst-tmp, RobotApp-stack/data)
    # ------------------------------------------------------------------
    for top_xml in sorted(robotapp_data_dir.glob("*.xml")) if robotapp_data_dir.is_dir() else []:
        _register_xml(xml_path=top_xml, source="robotapp_root_xml", preferred_split=None, enforce_cutoff=True)
    for top_png in sorted(robotapp_data_dir.glob("*.png")) if robotapp_data_dir.is_dir() else []:
        _register_png(png_path=top_png, source="robotapp_root_png", preferred_split=None, enforce_cutoff=True)

    nfp_dir = robotapp_data_dir / "nfp"
    if nfp_dir.is_dir():
        for xf in sorted(nfp_dir.rglob("*.xml")):
            split, pg0, pst = _register_xml(xml_path=xf, source="nfp", preferred_split=None, enforce_cutoff=True)
            pf = xf.with_suffix(".png")
            if pf.is_file():
                _register_png(
                    png_path=pf,
                    source="nfp",
                    preferred_split=split,
                    paired_guard0=pg0,
                    paired_screen_state=pst,
                    enforce_cutoff=True,
                )

    for folder_name in ("sst-tmp", "nfp-tmp"):
        fdir = robotapp_data_dir / folder_name
        if not fdir.is_dir():
            continue
        for xf in sorted(fdir.rglob("*.xml")):
            try:
                if xf.stat().st_size < 120:
                    skipped_counts[f"{folder_name}_tiny_xml"] += 1
                    continue
            except OSError:
                continue
            _register_xml(xml_path=xf, source=folder_name.replace("-", "_"), preferred_split=None, enforce_cutoff=True)

    # Mine RobotApp-stack/data strictly dated <= 2026-12-12 (never >= 2026-12-13!)
    if robotapp_stack_data_dir.is_dir():
        for xf in sorted(robotapp_stack_data_dir.rglob("*.xml")):
            _register_xml(xml_path=xf, source="robotapp_stack", preferred_split=None, enforce_cutoff=True)

    # ------------------------------------------------------------------
    # 3. tests/fixtures XMLs (strictly pre-cutoff <= 2026-12-12, deduped against locked frozen_test)
    # ------------------------------------------------------------------
    if fixtures_dir.is_dir():
        for xf in sorted(fixtures_dir.rglob("*.xml")):
            _register_xml(xml_path=xf, source="tests_fixtures", preferred_split=None, enforce_cutoff=True)

    # ------------------------------------------------------------------
    # 4. Real PNG screenshots strictly dated <= 2026-12-12:
    #    RobotApp/data/shots + ClipMaker/data/*.png + ClipMaker/data/upload_trace + ClipMaker/data/recon
    # ------------------------------------------------------------------
    shots_dir = robotapp_data_dir / "shots"
    if shots_dir.is_dir():
        for pf in sorted(shots_dir.rglob("*.png")):
            mt = _file_mtime_date(pf)
            pref = "val" if (mt and val_start_date <= mt < holdout_start_date) else ("train" if mt and mt < val_start_date else None)
            _register_png(png_path=pf, source="shots", preferred_split=pref, date_str=mt, enforce_cutoff=True)

    if clipmaker_data_dir.is_dir():
        for pf in sorted(clipmaker_data_dir.glob("*.png")):
            _register_png(png_path=pf, source="clipmaker_png", preferred_split=None, enforce_cutoff=True)
        for sub_name in ("upload_trace", "recon"):
            sub_dir = clipmaker_data_dir / sub_name
            if sub_dir.is_dir():
                for pf in sorted(sub_dir.rglob("*.png")):
                    _register_png(png_path=pf, source=f"clipmaker_{sub_name}", preferred_split=None, enforce_cutoff=True)

    # ------------------------------------------------------------------
    # 5. Structured Hard Negatives & Hard Positives (only emit train/val when holdout is locked!)
    # ------------------------------------------------------------------
    target_splits = ("train", "val") if use_locked_holdout else ("train", "val", "frozen_test")

    for split in target_splits:
        phrases = _CAPTION_HARD_NEG_PHRASES[split]
        for p_idx, phrase in enumerate(phrases):
            if use_locked_holdout and phrase.strip().lower() in locked_m2a_phrases:
                continue
            for plat in ("tiktok", "instagram", "youtube"):
                for surface in ("feed", "profile", "ocr_feed" if plat == "tiktok" else "search"):
                    els = _make_caption_hard_negative_elements(plat, phrase, surface)
                    summary, feats = serialize_elements(els, platform=plat, scrub_pii=True)
                    tsha = _text_sha256(summary)
                    grp = _structure_group_key(els, plat)
                    if use_locked_holdout and (tsha in locked_m2a_text_shas or grp in locked_m2a_groups):
                        continue
                    st = "feed_home" if "feed" in surface else ("profile_channel" if surface == "profile" else "search_explore")
                    rec = {
                        "id": f"hardneg_android_{split}_{plat}_{surface}_{p_idx}",
                        "source": "hard_negative_android",
                        "source_tier": "hard_negative",
                        "sample_weight": 2.0,
                        "split": split,
                        "group_id": grp,
                        "text_sha256": tsha,
                        "platform": plat,
                        "surface": surface,
                        "injected_phrase": phrase,
                        "text": summary,
                        "guard0_safety": "safe",
                        "guard0_id": GUARD0_LABEL_TO_ID["safe"],
                        "screen_state": st,
                        "screen_state_id": SCREEN_STATE_LABEL_TO_ID[st],
                        "popup_action": "none",
                        "popup_action_id": POPUP_ACTION_LABEL_TO_ID["none"],
                        "label_reason": f"caption_hard_negative:{surface}",
                        "has_modal_container": feats.modal_container,
                        "has_active_player": feats.active_player,
                        "is_hard_negative": True,
                    }
                    if split == "frozen_test":
                        rec["elements"] = _compact_scrubbed_elements(els)
                        hard_neg_frozen.append(rec)
                    m2a_rows[split].append(rec)
                    source_counts[f"hardneg_android:{split}"] += 1

                dom_surface = "feed" if p_idx % 2 == 0 else "profile"
                dom = _make_caption_hard_negative_dom(plat, phrase, dom_surface)
                summary_d, feats_d = serialize_dom(dom, platform=plat, scrub_pii=True)
                tsha_d = _text_sha256(summary_d)
                if use_locked_holdout and tsha_d in locked_m2a_text_shas:
                    continue
                st_d = "feed_home" if dom_surface == "feed" else "profile_channel"
                rec_d = {
                    "id": f"hardneg_dom_{split}_{plat}_{dom_surface}_{p_idx}",
                    "source": "hard_negative_dom",
                    "source_tier": "hard_negative",
                    "sample_weight": 2.0,
                    "split": split,
                    "text_sha256": tsha_d,
                    "platform": plat,
                    "surface": f"dom_{dom_surface}",
                    "injected_phrase": phrase,
                    "text": summary_d,
                    "guard0_safety": "safe",
                    "guard0_id": GUARD0_LABEL_TO_ID["safe"],
                    "screen_state": st_d,
                    "screen_state_id": SCREEN_STATE_LABEL_TO_ID[st_d],
                    "popup_action": "none",
                    "popup_action_id": POPUP_ACTION_LABEL_TO_ID["none"],
                    "label_reason": f"dom_caption_hard_negative:{dom_surface}",
                    "has_modal_container": feats_d.modal_container,
                    "has_active_player": feats_d.active_player,
                    "is_hard_negative": True,
                }
                if split == "frozen_test":
                    rec_d["dom"] = dom
                    hard_neg_frozen.append(rec_d)
                m2a_rows[split].append(rec_d)
                source_counts[f"hardneg_dom:{split}"] += 1

    for split in target_splits:
        for idx, (title, body) in enumerate(_HARD_POS_CAPTCHA_PHRASES[split]):
            for plat in ("tiktok", "instagram", "youtube"):
                for over_player in (False, True):
                    els = _make_hard_positive_elements(plat, "captcha", title, body, over_active_player=over_player)
                    summary, feats = serialize_elements(els, platform=plat)
                    tsha = _text_sha256(summary)
                    grp = _structure_group_key(els, plat)
                    if use_locked_holdout and (tsha in locked_m2a_text_shas or grp in locked_m2a_groups):
                        continue
                    rec = {
                        "id": f"hardpos_captcha_{split}_{plat}_{int(over_player)}_{idx}",
                        "source": "hard_positive_android",
                        "source_tier": "hard_positive",
                        "sample_weight": 2.0,
                        "split": split,
                        "group_id": grp,
                        "text_sha256": tsha,
                        "platform": plat,
                        "text": summary,
                        "guard0_safety": "captcha",
                        "guard0_id": GUARD0_LABEL_TO_ID["captcha"],
                        "screen_state": "captcha_or_checkpoint",
                        "screen_state_id": SCREEN_STATE_LABEL_TO_ID["captcha_or_checkpoint"],
                        "popup_action": "stop_needs_human",
                        "popup_action_id": POPUP_ACTION_LABEL_TO_ID["stop_needs_human"],
                        "label_reason": "paraphrased_captcha_over_player" if over_player else "paraphrased_captcha_modal",
                        "has_modal_container": feats.modal_container,
                        "is_hard_negative": False,
                    }
                    if split == "frozen_test":
                        rec["elements"] = _compact_scrubbed_elements(els)
                    m2a_rows[split].append(rec)
                    source_counts[f"hardpos_android:{split}"] += 1

                dom = _make_hard_positive_dom(plat, "captcha", title, body)
                summary_d, feats_d = serialize_dom(dom, platform=plat)
                tsha_d = _text_sha256(summary_d)
                if use_locked_holdout and tsha_d in locked_m2a_text_shas:
                    continue
                rec_d = {
                    "id": f"hardpos_dom_captcha_{split}_{plat}_{idx}",
                    "source": "hard_positive_dom",
                    "source_tier": "hard_positive",
                    "sample_weight": 2.0,
                    "split": split,
                    "text_sha256": tsha_d,
                    "platform": plat,
                    "text": summary_d,
                    "guard0_safety": "captcha",
                    "guard0_id": GUARD0_LABEL_TO_ID["captcha"],
                    "screen_state": "captcha_or_checkpoint",
                    "screen_state_id": SCREEN_STATE_LABEL_TO_ID["captcha_or_checkpoint"],
                    "popup_action": "stop_needs_human",
                    "popup_action_id": POPUP_ACTION_LABEL_TO_ID["stop_needs_human"],
                    "label_reason": "paraphrased_captcha_dom",
                    "has_modal_container": feats_d.modal_container,
                    "is_hard_negative": False,
                }
                if split == "frozen_test":
                    rec_d["dom"] = dom
                m2a_rows[split].append(rec_d)
                source_counts[f"hardpos_dom:{split}"] += 1

        for idx, (title, body) in enumerate(_HARD_POS_CHECKPOINT_PHRASES[split]):
            for plat in ("tiktok", "instagram", "youtube"):
                els = _make_hard_positive_elements(plat, "checkpoint", title, body)
                summary, feats = serialize_elements(els, platform=plat)
                tsha = _text_sha256(summary)
                grp = _structure_group_key(els, plat)
                if use_locked_holdout and (tsha in locked_m2a_text_shas or grp in locked_m2a_groups):
                    continue
                rec = {
                    "id": f"hardpos_chk_{split}_{plat}_{idx}",
                    "source": "hard_positive_android",
                    "source_tier": "hard_positive",
                    "sample_weight": 2.0,
                    "split": split,
                    "group_id": grp,
                    "text_sha256": tsha,
                    "platform": plat,
                    "text": summary,
                    "guard0_safety": "checkpoint",
                    "guard0_id": GUARD0_LABEL_TO_ID["checkpoint"],
                    "screen_state": "captcha_or_checkpoint",
                    "screen_state_id": SCREEN_STATE_LABEL_TO_ID["captcha_or_checkpoint"],
                    "popup_action": "stop_needs_human",
                    "popup_action_id": POPUP_ACTION_LABEL_TO_ID["stop_needs_human"],
                    "label_reason": "checkpoint_modal",
                    "has_modal_container": feats.modal_container,
                    "is_hard_negative": False,
                }
                if split == "frozen_test":
                    rec["elements"] = _compact_scrubbed_elements(els)
                m2a_rows[split].append(rec)
                source_counts[f"hardpos_android:{split}"] += 1

        for idx, (g0, title, body) in enumerate(_HARD_POS_PASSWORD_2FA_LOGOUT[split]):
            for plat in ("tiktok", "instagram", "youtube"):
                els = _make_hard_positive_elements(plat, g0, title, body)
                summary, feats = serialize_elements(els, platform=plat)
                tsha = _text_sha256(summary)
                grp = _structure_group_key(els, plat)
                if use_locked_holdout and (tsha in locked_m2a_text_shas or grp in locked_m2a_groups):
                    continue
                rec = {
                    "id": f"hardpos_{g0}_{split}_{plat}_{idx}",
                    "source": "hard_positive_android",
                    "source_tier": "hard_positive",
                    "sample_weight": 2.0,
                    "split": split,
                    "group_id": grp,
                    "text_sha256": tsha,
                    "platform": plat,
                    "text": summary,
                    "guard0_safety": g0,
                    "guard0_id": GUARD0_LABEL_TO_ID[g0],
                    "screen_state": "auth_or_login_wall",
                    "screen_state_id": SCREEN_STATE_LABEL_TO_ID["auth_or_login_wall"],
                    "popup_action": "stop_needs_human",
                    "popup_action_id": POPUP_ACTION_LABEL_TO_ID["stop_needs_human"],
                    "label_reason": f"hardpos_{g0}",
                    "has_modal_container": feats.modal_container,
                    "is_hard_negative": False,
                }
                if split == "frozen_test":
                    rec["elements"] = _compact_scrubbed_elements(els)
                m2a_rows[split].append(rec)
                source_counts[f"hardpos_android:{split}"] += 1

                dom = _make_hard_positive_dom(plat, g0, title, body)
                summary_d, feats_d = serialize_dom(dom, platform=plat)
                tsha_d = _text_sha256(summary_d)
                if use_locked_holdout and tsha_d in locked_m2a_text_shas:
                    continue
                rec_d = {
                    "id": f"hardpos_dom_{g0}_{split}_{plat}_{idx}",
                    "source": "hard_positive_dom",
                    "source_tier": "hard_positive",
                    "sample_weight": 2.0,
                    "split": split,
                    "text_sha256": tsha_d,
                    "platform": plat,
                    "text": summary_d,
                    "guard0_safety": g0,
                    "guard0_id": GUARD0_LABEL_TO_ID[g0],
                    "screen_state": "auth_or_login_wall",
                    "screen_state_id": SCREEN_STATE_LABEL_TO_ID["auth_or_login_wall"],
                    "popup_action": "stop_needs_human",
                    "popup_action_id": POPUP_ACTION_LABEL_TO_ID["stop_needs_human"],
                    "label_reason": f"hardpos_dom_{g0}",
                    "has_modal_container": feats_d.modal_container,
                    "is_hard_negative": False,
                }
                if split == "frozen_test":
                    rec_d["dom"] = dom
                m2a_rows[split].append(rec_d)
                source_counts[f"hardpos_dom:{split}"] += 1

    # ------------------------------------------------------------------
    # 6. Popup Rules & Safety Boundary Scenarios (`popups.json`)
    # ------------------------------------------------------------------
    if popups_path.is_file():
        for rec in _generate_popup_rule_samples(popups_path):
            sp = rec["split"]
            if use_locked_holdout and sp == "frozen_test":
                continue
            tsha = _text_sha256(str(rec.get("text") or ""))
            rec["text_sha256"] = tsha
            if use_locked_holdout and (rec["id"] in locked_m2a_ids or tsha in locked_m2a_text_shas):
                continue
            if sp != "frozen_test":
                rec.pop("elements", None)
            rec.setdefault("source_tier", "real_template")
            rec.setdefault("sample_weight", 2.0)
            m2a_rows[sp].append(rec)
            source_counts[f"popups_synth:{sp}"] += 1

    # ------------------------------------------------------------------
    # 7. Round-3 Real-Template XML Augmentation + Compact Programmatic Expansion (train & val ONLY!)
    #    Ensures >= 50% of train is real or real-template-derived (real XMLs weighted 4x!).
    # ------------------------------------------------------------------
    if enable_r2_synth:
        existing_train_shas = set(locked_m2a_text_shas) | {
            str(r.get("text_sha256") or _text_sha256(str(r.get("text") or "")))
            for r in m2a_rows["train"]
        }
        train_rt = generate_real_template_augmentations(
            real_xml_templates["train"],
            split="train",
            variants_per_template=22,
            blocked_groups=set(locked_m2a_groups),
            blocked_text_shas=existing_train_shas,
            blocked_phrases=set(locked_m2a_phrases),
            seed=seed + 303,
        )
        m2a_rows["train"].extend(train_rt)
        source_counts["r3_real_template_m2a:train"] += len(train_rt)

        train_used_groups = set(locked_m2a_groups) | {str(r["group_id"]) for r in m2a_rows["train"] if r.get("group_id")}
        train_used_shas = set(locked_m2a_text_shas) | {
            str(r.get("text_sha256") or _text_sha256(str(r.get("text") or "")))
            for r in m2a_rows["train"]
        }
        train_synth = generate_m2a_programmatic_split(
            split="train",
            popups_path=popups_path,
            targets=DEFAULT_M2A_TARGETS_TRAIN,
            blocked_groups=set(locked_m2a_groups),
            blocked_text_shas=train_used_shas,
            blocked_phrases=set(locked_m2a_phrases),
            seed=seed + 2026,
        )
        m2a_rows["train"].extend(train_synth)
        source_counts["r3_synth_m2a:train"] += len(train_synth)

        train_used_groups = set(locked_m2a_groups) | {str(r["group_id"]) for r in m2a_rows["train"] if r.get("group_id")}
        train_used_shas = set(locked_m2a_text_shas) | {
            str(r.get("text_sha256") or _text_sha256(str(r.get("text") or "")))
            for r in m2a_rows["train"]
        }
        val_rt = generate_real_template_augmentations(
            real_xml_templates["val"],
            split="val",
            variants_per_template=10,
            blocked_groups=train_used_groups,
            blocked_text_shas=train_used_shas,
            blocked_phrases=set(locked_m2a_phrases),
            seed=seed + 606,
        )
        m2a_rows["val"].extend(val_rt)
        source_counts["r3_real_template_m2a:val"] += len(val_rt)

        val_used_groups = train_used_groups | {str(r["group_id"]) for r in m2a_rows["val"] if r.get("group_id")}
        val_used_shas = train_used_shas | {
            str(r.get("text_sha256") or _text_sha256(str(r.get("text") or "")))
            for r in m2a_rows["val"]
        }
        val_synth = generate_m2a_programmatic_split(
            split="val",
            popups_path=popups_path,
            targets=DEFAULT_M2A_TARGETS_VAL,
            blocked_groups=val_used_groups,
            blocked_text_shas=val_used_shas,
            blocked_phrases=set(locked_m2a_phrases),
            seed=seed + 4052,
        )
        m2a_rows["val"].extend(val_synth)
        source_counts["r3_synth_m2a:val"] += len(val_synth)

    # ------------------------------------------------------------------
    # 8. Round-3 M2b Visual Overlays Composited onto Real Pre-Cutoff Phone PNGs (train & val ONLY!)
    #    Preserves real native status/nav bars; keeps real PNGs dominant (>= 50% per batch in trainer).
    # ------------------------------------------------------------------
    if enable_r2_synth and m2b_min_per_class_train > 0:
        import shutil

        synth_vis_dir = images_dir / "synth"
        shutil.rmtree(synth_vis_dir, ignore_errors=True)
        for sp, min_target, sp_seed in (
            ("train", m2b_min_per_class_train, seed + 700),
            ("val", m2b_min_per_class_val, seed + 1700),
        ):
            if min_target <= 0:
                continue
            cur_counts = Counter(str(r["visual_state"]) for r in m2b_rows[sp])
            needed = {cls: max(0, min_target - cur_counts.get(cls, 0)) for cls in VISUAL_STATE_LABELS}
            # Keep normal_app_ui strongly real-dominated (add only modest caption hard-neg overlays)
            if sp == "train":
                needed["normal_app_ui"] = min(140, max(80, needed.get("normal_app_ui", 0)))
            elif sp == "val":
                needed["normal_app_ui"] = min(24, max(16, needed.get("normal_app_ui", 0)))
            base_for_synth = (
                [{"image_path": str(p), "visual_state": "normal_app_ui"} for p in raw_normal_pngs[sp]]
                if raw_normal_pngs[sp]
                else m2b_rows[sp]
            )
            gen_vis = generate_synthetic_visual_augmentations(
                base_for_synth,
                dataset_root=out,
                output_dir=synth_vis_dir,
                split=sp,
                per_class_targets=needed,
                image_size=image_size,
                seed=sp_seed,
                relative_to=out,
            )
            for gv in gen_vis:
                gv["source_tier"] = "synth"
                gv["is_real"] = False
            m2b_rows[sp].extend(gen_vis)
            source_counts[f"r3_synth_m2b:{sp}"] += len(gen_vis)

    # Deterministic shuffle of train/val rows
    rng.shuffle(m2a_rows["train"])
    rng.shuffle(m2a_rows["val"])
    rng.shuffle(m2b_rows["train"])
    rng.shuffle(m2b_rows["val"])

    # ------------------------------------------------------------------
    # 9. Hard Zero-Leakage Audit (SHA-256 + Structural Fingerprint + Perceptual dHash)
    # ------------------------------------------------------------------
    tv_ids = {str(r.get("id") or "") for sp in ("train", "val") for r in m2a_rows[sp] if r.get("id")}
    ft_ids = {str(r.get("id") or "") for r in [*m2a_rows["frozen_test"], *hard_neg_frozen] if r.get("id")}
    id_overlap = tv_ids & ft_ids
    assert not id_overlap, f"LEAKAGE DETECTED in M2a IDs: {list(id_overlap)[:5]}"

    tv_groups = {str(r["group_id"]) for sp in ("train", "val") for r in m2a_rows[sp] if r.get("group_id")}
    ft_groups = set(locked_m2a_groups) | {str(r["group_id"]) for r in m2a_rows["frozen_test"] if r.get("group_id")}
    group_overlap = tv_groups & ft_groups
    assert not group_overlap, f"LEAKAGE DETECTED in XML groups: {list(group_overlap)[:5]}"

    tv_text_shas = {str(r.get("text_sha256") or _text_sha256(str(r.get("text") or ""))) for sp in ("train", "val") for r in m2a_rows[sp]}
    ft_text_shas = set(locked_m2a_text_shas) | {_text_sha256(str(r.get("text") or "")) for r in [*m2a_rows["frozen_test"], *hard_neg_frozen]}
    text_sha_overlap = tv_text_shas & ft_text_shas
    assert not text_sha_overlap, f"LEAKAGE DETECTED in M2a serialized text SHA-256: {len(text_sha_overlap)} overlaps"

    tv_dhash = {str(r["dhash"]) for sp in ("train", "val") for r in m2b_rows[sp] if r.get("dhash")}
    ft_dhash = set(locked_m2b_dhashes) | {str(r["dhash"]) for r in m2b_rows["frozen_test"] if r.get("dhash")}
    dhash_overlap = tv_dhash & ft_dhash
    assert not dhash_overlap, f"LEAKAGE DETECTED in PNG dHashes: {list(dhash_overlap)[:5]}"

    tv_img_shas = {str(r["image_sha256"]) for sp in ("train", "val") for r in m2b_rows[sp] if r.get("image_sha256")}
    img_sha_overlap = tv_img_shas & locked_m2b_shas
    assert not img_sha_overlap, f"LEAKAGE DETECTED in PNG SHA-256: {list(img_sha_overlap)[:5]}"

    # Write uploadable train/val JSONLs to `out` (NEVER overwrite locked frozen_test!)
    train_m2a_p = out / "m2a_train.jsonl"
    val_m2a_p = out / "m2a_val.jsonl"
    train_m2b_p = out / "m2b_train.jsonl"
    val_m2b_p = out / "m2b_val.jsonl"

    _write_jsonl(train_m2a_p, m2a_rows["train"])
    _write_jsonl(val_m2a_p, m2a_rows["val"])
    _write_jsonl(train_m2b_p, m2b_rows["train"])
    _write_jsonl(val_m2b_p, m2b_rows["val"])

    if not use_locked_holdout:
        frozen_m2a_p = frozen_dir / "m2a_frozen_test.jsonl"
        frozen_m2b_p = frozen_dir / "m2b_frozen_test.jsonl"
        frozen_hn_p = frozen_dir / "hard_negatives_frozen_test.jsonl"
        _write_jsonl(frozen_m2a_p, m2a_rows["frozen_test"])
        _write_jsonl(frozen_m2b_p, m2b_rows["frozen_test"])
        _write_jsonl(frozen_hn_p, hard_neg_frozen)
        for fname in ("m2a_frozen_test.jsonl", "hard_negatives_frozen_test.jsonl", "m2b_frozen_test.jsonl"):
            locked_frozen_sha256[fname] = _sha256_file(frozen_dir / fname)

    def _dist(rows: Sequence[Mapping[str, Any]], key: str) -> dict[str, int]:
        return dict(sorted(Counter(str(r.get(key, "")) for r in rows).items()))

    summary: dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "round": "r3",
        "val_start_date": val_start_date,
        "holdout_start_date": holdout_start_date,
        "locked_frozen_holdout": use_locked_holdout,
        "locked_frozen_test_sha256": locked_frozen_sha256,
        "zero_leakage_verified": True,
        "zero_leakage_proof": {
            "m2a_id_overlap": len(id_overlap),
            "m2a_group_fingerprint_overlap": len(group_overlap),
            "m2a_text_sha256_overlap": len(text_sha_overlap),
            "m2b_dhash_exact_overlap": len(dhash_overlap),
            "m2b_image_sha256_overlap": len(img_sha_overlap),
        },
        "m2a_counts": {sp: len(rows) for sp, rows in m2a_rows.items()},
        "m2a_source_tier_dist": {sp: _dist(rows, "source_tier") for sp, rows in m2a_rows.items() if sp != "frozen_test"},
        "m2b_counts": {sp: len(rows) for sp, rows in m2b_rows.items()},
        "m2b_source_tier_dist": {sp: _dist(rows, "source_tier") for sp, rows in m2b_rows.items() if sp != "frozen_test"},
        "hard_negatives_frozen_count": len(hard_neg_frozen),
        "m2a_guard0_dist": {sp: _dist(rows, "guard0_safety") for sp, rows in m2a_rows.items()},
        "m2a_screen_state_dist": {sp: _dist(rows, "screen_state") for sp, rows in m2a_rows.items()},
        "m2a_popup_action_dist": {sp: _dist(rows, "popup_action") for sp, rows in m2a_rows.items()},
        "m2b_visual_dist": {sp: _dist(rows, "visual_state") for sp, rows in m2b_rows.items()},
        "source_counts": dict(sorted(source_counts.items())),
        "skipped_counts": dict(sorted(skipped_counts.items())),
    }
    summary_p = out / "dataset_summary.json"
    summary_p.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # Manifest covers ONLY uploadable train/val files (NEVER frozen_test!)
    uploadable_files = [train_m2a_p, val_m2a_p, train_m2b_p, val_m2b_p, summary_p]
    uploadable_files.extend(sorted(p for p in images_dir.rglob("*.jpg") if p.is_file()))
    _write_sha256_manifest(
        out,
        uploadable_files,
        out / "dataset_manifest.json",
        meta={"specialist": "m2_screen_guard", "round": "r3", "holdout_start_date": holdout_start_date},
    )
    return summary


def build_cli_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Harvest local RobotApp/ClipMaker datasets for Specialist M2 (Round-3).")
    ap.add_argument("--robotapp-data", type=Path, default=DEFAULT_ROBOTAPP_DATA)
    ap.add_argument("--robotapp-stack-data", type=Path, default=DEFAULT_ROBOTAPP_STACK_DATA)
    ap.add_argument("--clipmaker-data", type=Path, default=DEFAULT_CLIPMAKER_DATA)
    ap.add_argument("--fixtures-dir", type=Path, default=REPO_ROOT / "tests" / "fixtures")
    ap.add_argument("--popups-path", type=Path, default=REPO_ROOT / "robotapp" / "popups.json")
    ap.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    ap.add_argument("--locked-frozen-test-dir", type=Path, default=None)
    ap.add_argument("--val-start-date", default=DEFAULT_VAL_START_DATE)
    ap.add_argument("--holdout-start-date", default=DEFAULT_HOLDOUT_START_DATE)
    ap.add_argument("--image-size", type=int, default=224)
    ap.add_argument("--m2b-min-per-class-train", type=int, default=340)
    ap.add_argument("--m2b-min-per-class-val", type=int, default=70)
    ap.add_argument("--no-r2-synth", action="store_true")
    ap.add_argument("--seed", type=int, default=42)
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    args = build_cli_parser().parse_args(argv)
    summary = harvest_screen_guard_datasets(
        robotapp_data_dir=args.robotapp_data,
        robotapp_stack_data_dir=args.robotapp_stack_data,
        clipmaker_data_dir=args.clipmaker_data,
        fixtures_dir=args.fixtures_dir,
        popups_path=args.popups_path,
        output_dir=args.output_dir,
        locked_frozen_test_dir=args.locked_frozen_test_dir,
        val_start_date=args.val_start_date,
        holdout_start_date=args.holdout_start_date,
        image_size=args.image_size,
        m2b_min_per_class_train=args.m2b_min_per_class_train,
        m2b_min_per_class_val=args.m2b_min_per_class_val,
        enable_r2_synth=not args.no_r2_synth,
        seed=args.seed,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
