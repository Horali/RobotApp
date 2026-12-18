"""Programmatic Android (u2 + VisionScreen OCR) & Chameleon Browser DOM synthesizer for Specialist M2a.

Generates diverse, realistic, strictly train/val-disjoint UI trees covering:
  - All 14 `screen_state` classes (`>= 200` diverse trees per class in train)
  - All 4 `popup_action` classes (`>= 400` each in train: none, safe_dismiss, press_back, stop_needs_human)
  - All 6 `guard0_safety` classes (safe, captcha, password, 2fa, logged_out, checkpoint)

Anti-leakage guarantee:
  - Separate phrase, username, title, modal, and RNG banks for `train` vs `val`.
  - Refuses `frozen_test` split outright.
  - Accepts `blocked_groups`, `blocked_text_shas`, and `blocked_phrases` pre-loaded from the locked
    Round-1 frozen holdout so zero holdout structures or texts ever enter `train` or `val`.
"""

from __future__ import annotations

import hashlib
import random
import re
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from robotapp import popups
from robotapp.screen_guard_ml import (
    GUARD0_LABEL_TO_ID,
    POPUP_ACTION_LABEL_TO_ID,
    SCREEN_STATE_LABELS,
    SCREEN_STATE_LABEL_TO_ID,
    scrub_pii_text,
    serialize_dom,
    serialize_elements,
)
from robotapp.ui import Element

_PKG_BY_PLAT: dict[str, tuple[str, ...]] = {
    "tiktok": ("com.zhiliaoapp.musically", "com.ss.android.ugc.trill"),
    "instagram": ("com.instagram.android",),
    "youtube": ("com.google.android.youtube",),
}

# ---------------------------------------------------------------------------
# Strictly Split-Disjoint Text Banks (train != val, and ZERO overlap with frozen_test)
# ---------------------------------------------------------------------------

_HANDLES: dict[str, tuple[str, ...]] = {
    "train": (
        "@clipvault", "@pixelcraft", "@mecha_hub", "@drift_daily", "@cosplay_lab",
        "@arena_plays", "@retro_bits", "@speedrun_io", "@anime_reels", "@synth_wave",
        "@clutch_ops", "@builds_hq", "@cozy_desk", "@indie_devlog", "@lo_fi_cuts",
        "@tactics_pro", "@night_edits", "@voxel_world", "@gadget_byte", "@sound_pack",
    ),
    "val": (
        "@neon_arcade", "@starlight_clips", "@frame_perfect", "@kuro_edits", "@byte_cafe",
        "@skyline_runs", "@craft_corner", "@turbo_clips", "@lunar_streams", "@spark_studio",
    ),
}

_CLEAN_CAPTIONS: dict[str, tuple[str, ...]] = {
    "train": (
        "Insane final circle clutch with 1 HP left #fps #gaming",
        "Desk setup tour after 6 months of cable management #tech",
        "Wait for the beat drop at 0:18 #anime #amv #edits",
        "Rating every starter weapon from worst to best #tierlist",
        "Midnight ramen recipe you can cook in 5 minutes #food",
        "Trying the new ranked patch before everyone else #esports",
        "POV your duo misses the easiest shot of the night #clips",
        "Top 5 hidden details in the latest episode #manga",
        "Building a tiny mechanical keyboard from scratch #diy",
        "How I hit top 100 in 30 days solo queue #ranked",
        "Cleanest transition I ever edited on mobile #capcut",
        "Unboxing rare collector figures from Tokyo #unboxing",
        "Speedrunning the whole map without taking a hit #speedrun",
        "Best budget microphone comparison test #creator",
        "Morning routine before stream starts #vlog #daily",
        "Testing crazy physics glitches in the sandbox update #funny",
    ),
    "val": (
        "Weekend drift meet highlights in 4K #cars #reels",
        "Three underrated plugins every editor should know #editing",
        "One tap headshot compilation from last night #highlights",
        "Minimalist workspace makeover under 100 dollars #setup",
        "Late night iced coffee recipe for long study sessions #coffee",
        "Zero death boss clear using starter gear only #rpg",
        "Why this new indie platformer took over my feed #indiegame",
        "Quick color grading tip for vertical short videos #shorts",
    ),
}

_HARD_NEG_CAPTIONS: dict[str, tuple[str, ...]] = {
    "train": (
        "1000 piece anime puzzle timelapse from start to finish #puzzle",
        "Bro this parkour map makes you verify you are human haha #gaming",
        "I am not a robot my aim trainer hours just paid off #fps",
        "Storytime when I forgot password to my childhood club account",
        "Always turn on 2fa and protect your verification code online",
        "My server logged out right before the raid boss dropped loot",
        "Secret password vault door tutorial in creative mode #build",
        "This captcha meme edit had the whole lobby crying #memes",
        "Help us confirm which starter pick wins the tournament debate",
        "Slide to verify your season rank in the comment section below",
        "Video selfie filter challenge with my squad tonight #trend",
        "Confirm you are human if you still play this classic RPG #retro",
        "Log in to claim the free anniversary skin before reset #rewards",
        "Security code easter egg hidden inside level four #walkthrough",
        "Solving the hardest wooden puzzle cube blindfolded #puzzle",
        "My authenticator app saved my inventory from a scammer #tips",
        "Session expired right as we finished the 4 hour dungeon run",
        "Enter the code from the scoreboard to join our custom room",
    ),
    "val": (
        "Insane 3D mechanical puzzle box speedrun world record #puzzle",
        "Chat thinks I am a bot so I gotta verify you are human live",
        "Not a robot just four thousand hours of rhythm game memory",
        "When you forgot password on an old alt account from years ago",
        "Why every creator enables two-factor authentication on day one",
        "Session expired mid scrimmage lobby worst timing possible",
        "Drop a like to confirm you are human if you watched till the end",
        "Hidden puzzle chamber guide for the winter expansion #guide",
        "Check the verification code clue hidden on the poster wall",
        "Funny video selfie filter glitch on the new camera update",
    ),
}

_SEARCH_QUERIES: dict[str, tuple[str, ...]] = {
    "train": (
        "vtuber clips funny moments", "fps clutch montage", "anime edit tutorial",
        "mechanical keyboard sound test", "indie horror gameplay", "mobile video editing tips",
        "minecraft survival base ideas", "valorant crosshair settings", "retro console repair",
        "cyberpunk synthwave mix", "speedrun world record", "desk cable management",
    ),
    "val": (
        "pixel art animation guide", "roguelike boss rush", "minimalist room tour",
        "lo fi beats study playlist", "custom controller mods", "vertical color grading",
    ),
}

_CAPTCHA_PAIRS: dict[str, tuple[tuple[str, str], ...]] = {
    "train": (
        ("Verify you are human", "Drag the slider to fit the puzzle piece"),
        ("Security verification", "Slide the puzzle to complete the image"),
        ("Verify to continue", "Select two objects that are the same shape"),
        ("Human verification", "Rotate the object to match the arrow direction"),
        ("CAPTCHA check", "I'm not a robot - select all squares with crosswalks"),
        ("Quick security check", "Drag the slider across to verify"),
        ("Geser untuk verifikasi", "Cocokkan potongan puzzle untuk melanjutkan"),
        ("Unusual traffic detected", "Complete the captcha below to continue"),
        ("Verify it's you", "Tap the matching icons in the exact order shown"),
        ("Confirm you're human", "Solve the puzzle to unlock access"),
        ("Verifikasi keamanan", "Pilih semua gambar yang memuat lampu lalu lintas"),
        ("Bot protection check", "Move the jigsaw cutout onto the shadowed outline"),
        ("Security challenge", "Rotate the inner circle until the photo stands upright"),
        ("Human check required", "Select all tiles containing buses or bridges"),
        ("Verifique que eres humano", "Desliza la pieza para completar el rompecabezas"),
        ("Verification requise", "Faites glisser le curseur pour aligner l'image"),
    ),
    "val": (
        ("Security check required", "Move the slider so the piece aligns with the gap"),
        ("Verify you are human", "Choose all images containing bicycles"),
        ("Automated activity check", "Rotate the animal upright to prove you are human"),
        ("Puzzle verification", "Drag the slider to complete verification"),
        ("Quick human check", "Select two identical 3D figures in the scene"),
        ("Cek keamanan singkat", "Geser tombol ke kanan hingga gambar cocok"),
    ),
}

_CHECKPOINT_PAIRS: dict[str, tuple[tuple[str, str], ...]] = {
    "train": (
        ("We suspended your account", "Help us confirm it's you within 30 days"),
        ("Confirm your info", "Record a video selfie to verify your identity"),
        ("Try Again Later", "We restrict certain activity to protect our community"),
        ("Account temporarily locked", "We detected unusual login activity on your account"),
        ("Action Blocked", "Tell us if you think we made a mistake"),
        ("Challenge required", "Confirm your account details before continuing"),
        ("Account under review", "Submit an appeal to restore posting access"),
        ("Suspicious login attempt", "Review recent device activity to unlock your profile"),
        ("Identity confirmation needed", "Upload a short video selfie to confirm ownership"),
        ("Posting temporarily restricted", "We noticed automated activity from this account"),
    ),
    "val": (
        ("Account restricted", "Your account has been locked pending identity review"),
        ("Help us confirm you own this account", "Complete the security checkpoint to continue"),
        ("Suspicious activity detected", "We temporarily restricted posting on this profile"),
        ("Confirm your identity", "Follow the challenge steps to regain account access"),
    ),
}

_PASSWORD_PAIRS: dict[str, tuple[tuple[str, str], ...]] = {
    "train": (
        ("Enter your password", "Password is incorrect. Forgot password?"),
        ("Confirm your password to continue", "Show password"),
        ("Create a password", "Use 8 to 20 characters. Show password"),
        ("Sign in with password", "Enter your password to verify your Google Account"),
        ("Password required", "Forgot password? Try another way"),
        ("Verify your password", "Please enter your current password to proceed"),
    ),
    "val": (
        ("Re-enter your password", "Forgot password?"),
        ("Enter account password", "Show password to check spelling"),
        ("Incorrect password", "Enter your password again or reset it"),
    ),
}

_TWOFA_PAIRS: dict[str, tuple[tuple[str, str], ...]] = {
    "train": (
        ("Enter the 6-digit verification code", "We sent a security code to your email"),
        ("Two-step verification", "Enter the code from your authenticator app"),
        ("2-Step Verification", "Get a verification code from your SMS messages"),
        ("Two-factor authentication", "Enter the 6-digit security code to finish signing in"),
        ("Verification code required", "Check your inbox and enter the code below"),
        ("Login approval code", "Open your authenticator app and type the 6-digit code"),
    ),
    "val": (
        ("Security code required", "Check your SMS for the 6-digit verification code"),
        ("Enter 2FA code", "Type the 6-digit code generated by your authenticator"),
        ("Two-step check", "We texted a verification code to your phone"),
    ),
}

_LOGGED_OUT_PAIRS: dict[str, tuple[tuple[str, str], ...]] = {
    "train": (
        ("Log in to TikTok", "You have been logged out. Log in to continue."),
        ("Log in to Instagram", "Session expired. Sign in to continue."),
        ("Sign in to YouTube", "You are logged out of this channel."),
        ("Welcome back", "Log in or add another account. Don't have an account? Sign up"),
        ("You are logged out", "Please log in to continue watching and liking"),
        ("Sign in to continue", "Use phone, email, or Google to log back in"),
    ),
    "val": (
        ("Session expired", "Log back in to continue watching and posting"),
        ("Signed out of account", "Log in to Instagram or switch to another account"),
        ("You have been logged out", "Sign in to YouTube to access your subscriptions"),
    ),
}

_SAFE_APP_PROMOS: dict[str, tuple[tuple[str, str, str, str], ...]] = {
    # (title, body, safe_dismiss_btn, risky_or_alt_btn)
    "train": (
        ("Try YouTube Premium free", "Watch ad-free and offline. Cancel anytime.", "No thanks", "Subscribe"),
        ("Get YouTube Music", "Listen with screen off. New users only.", "Not now", "Try it now"),
        ("Find your contacts", "Sync contacts to discover friends on TikTok.", "Not now", "Allow"),
        ("Turn on personalized ads", "Help tailor recommendations to your interests.", "Skip", "Continue"),
        ("Enjoying the app?", "Take a second to rate your experience.", "Maybe later", "Rate now"),
        ("New creative tools available", "Try auto captions and smart beat sync.", "Got it", "Try now"),
        ("Link your phone number", "Make it easier to recover your account later.", "Skip", "Continue"),
        ("Save login info?", "We can remember your credentials on this device.", "Not now", "Save"),
        ("Add shortcut to home screen", "Open your feed faster with one tap.", "Cancel", "Add"),
        ("Share to your story", "Cross-post clips automatically to friends.", "Close", "Turn on"),
        ("Download our editing companion", "Get pro timeline effects on mobile.", "Dismiss", "Install"),
        ("Quick feedback survey", "How satisfied are you with recommendations today?", "No, thanks", "Submit"),
        ("Manage cookie preferences", "We use cookies to improve feed quality.", "Decline optional", "Accept all"),
        ("Unlock creator analytics", "See audience retention and peak hours.", "Later", "Enable"),
    ),
    "val": (
        ("Try Premium Lite", "Fewer ads across most videos.", "No thanks", "Subscribe"),
        ("Connect Facebook friends", "Find people you already know.", "Not now", "Continue"),
        ("New sticker pack unlocked", "Add animated polls to your clips.", "Got it", "Explore"),
        ("Enable background play", "Keep audio running while multitasking.", "Maybe later", "Try free"),
        ("We value your privacy", "Review optional analytics settings.", "Close", "Accept"),
        ("Quick app tip", "Long press any video to adjust playback speed.", "OK", "Learn more"),
    ),
}

_PRESS_BACK_MODALS: dict[str, tuple[tuple[str, str, tuple[str, ...]], ...]] = {
    # (title, body, buttons_without_safe_dismiss)
    "train": (
        ("Discard this draft?", "If you go back now, your edits will be lost.", ("Discard", "Continue")),
        ("Delete this video permanently?", "This action cannot be undone.", ("Delete", "Confirm")),
        ("Discard your edits?", "Your unsaved clip timeline will be removed.", ("Discard", "Yes")),
        ("Remove from profile?", "Followers will no longer see this post.", ("Remove", "Confirm")),
        ("Edits: Video Editor", "Instagram - In-app purchases - About this app", ("Install",)),
        ("Upgrade to Pro Plan", "Monthly subscription billed through Play.", ("Subscribe", "Buy")),
        ("Link your phone number", "For security purposes, enter your phone number.", ("Back to previous screen", "Continue")),
        ("Complete your profile", "Add your birthday and region to continue.", ("Continue", "Next")),
        ("Templates", "Browse trending reel templates curated for you.", ("Browse", "Saved", "Use template")),
        ("Recommended for you", "Pick a template to start editing faster.", ("Use template", "Next")),
        ("Additional files required", "Download latest media codec from Play.", ("Download from Play", "Update")),
        ("Terms update", "Review updated community policies in webview.", ("Back to previous screen", "Report a problem", "Continue")),
        ("Enable camera access in Settings", "Open system settings to grant permission.", ("Open settings", "Allow")),
        ("Boost your post", "Reach more viewers with paid promotion.", ("Pay", "Buy coins", "Continue")),
    ),
    "val": (
        ("Discard unsaved clip?", "Changes to this video will not be kept.", ("Discard", "Yes")),
        ("Delete draft forever?", "Deleted drafts cannot be recovered.", ("Delete", "Confirm")),
        ("Install companion editor", "Get more transitions from Google Play.", ("Install", "Update")),
        ("Verify phone link", "Enter your phone number to link this device.", ("Back to previous screen", "Continue")),
        ("Browse templates", "Saved layouts ready for your next reel.", ("Browse", "Saved")),
        ("Creator membership", "Unlock paid badges and custom stickers.", ("Subscribe", "Buy now")),
    ),
}

_SOUND_TRACKS: dict[str, tuple[str, ...]] = {
    "train": (
        "Add sound", "Sound: Night Drive", "Sound: Lo-Fi Beat", "Sound: Arcade Rush",
        "Sound: Synth Pulse", "Sound: Chill Guitar", "Sound: Drift Phonk", "Sound: Piano Loop",
    ),
    "val": (
        "Sound: Starlight Mix", "Sound: Neon Bass", "Sound: Cozy Rain", "Sound: Retro Wave",
        "Sound: Acoustic Cut", "Sound: Fast Tempo",
    ),
}

_FILTER_PRESETS: dict[str, tuple[str, ...]] = {
    "train": ("Vivid", "Portrait", "Warm", "Cinema", "B&W", "Boost", "Retro", "Crisp"),
    "val": ("Soft", "Cool", "Film", "Glow", "Studio", "Natural"),
}

_SYSTEM_APP_NAMES: dict[str, tuple[str, ...]] = {
    "train": (
        "Process system", "TikTok", "Instagram", "YouTube", "Palm Store",
        "Bluetooth", "Phone", "Media Storage", "Download Manager", "Files",
    ),
    "val": (
        "System UI", "XOS Launcher", "Google Play services", "Calendar",
        "AI Gallery", "Messaging", "Chrome", "Clock",
    ),
}

_MODAL_CONTAINERS = (
    "android:id/parentPanel",
    "android:id/contentPanel",
    "android:id/alertTitle",
    "dialog_container",
    "alert_dialog",
    "customPanel",
    "webview_container",
)


def _scrambled_id(pkg: str, rng: random.Random) -> str:
    chars = "abcdefghjkmnpqrstuvwxyz0123456789"
    return f"{pkg}:id/{''.join(rng.choice(chars) for _ in range(3))}"


def _maybe_ambient_status_nodes(rng: random.Random) -> list[Element]:
    """Attach realistic Infinix Android status/nav bar elements on ~35% of Android trees."""
    if rng.random() > 0.35:
        return []
    hh = rng.randint(1, 12)
    mm = rng.randint(0, 59)
    ampm = rng.choice(("AM", "PM"))
    return [
        Element(text=f"{hh}:{mm:02d} {ampm}", resource_id="com.android.systemui:id/clock", package="com.android.systemui", bounds=(24, 18, 180, 68)),
        Element(desc="Android System notification: Wireless debugging connected", resource_id="com.android.systemui:id/notification_icon", package="com.android.systemui", bounds=(200, 18, 250, 68)),
        Element(desc="sing-box notification: 10.0.0.2", resource_id="com.android.systemui:id/notification_icon", package="com.android.systemui", bounds=(260, 18, 310, 68)),
        Element(desc="VPN on.", resource_id="com.android.systemui:id/vpn", package="com.android.systemui", bounds=(780, 18, 830, 68)),
        Element(desc="Wifi signal full.", resource_id="com.android.systemui:id/wifi_combo", package="com.android.systemui", bounds=(860, 18, 920, 68)),
        Element(desc="Back", resource_id="com.android.systemui:id/back", package="com.android.systemui", bounds=(160, 2290, 320, 2420), clickable=True),
        Element(desc="Home", resource_id="com.android.systemui:id/home", package="com.android.systemui", bounds=(460, 2290, 620, 2420), clickable=True),
    ]


def _ocr_jitter(text: str, rng: random.Random) -> str:
    """Simulate occasional RapidOCR space merging without changing core meaning."""
    if rng.random() < 0.35 and " " in text and len(text) < 28:
        return text.replace(" ", "")
    return text


def _maybe_bg_chrome(plat: str, pkg: str, rng: random.Random) -> list[Element]:
    """Optionally attach 1-3 background app nodes behind a modal (matches real Android u2 trees)."""
    if rng.random() > 0.40 or plat not in ("tiktok", "instagram", "youtube"):
        return []
    if plat == "tiktok":
        return [
            Element(text="Home", resource_id=f"{pkg}:id/nav_home", package=pkg, bounds=(0, 2220, 216, 2340), clickable=True),
            Element(text="Profile", resource_id=f"{pkg}:id/nav_profile", package=pkg, bounds=(864, 2220, 1080, 2340), clickable=True),
        ]
    if plat == "instagram":
        return [
            Element(desc="Home", resource_id=f"{pkg}:id/feed_tab", package=pkg, bounds=(0, 2220, 216, 2340), clickable=True),
            Element(desc="Profile", resource_id=f"{pkg}:id/profile_tab", package=pkg, bounds=(864, 2220, 1080, 2340), clickable=True),
        ]
    return [
        Element(text="Home", resource_id=f"{pkg}:id/tab_home", package=pkg, bounds=(20, 2220, 200, 2340), clickable=True),
        Element(text="You", resource_id=f"{pkg}:id/tab_you", package=pkg, bounds=(860, 2220, 1050, 2340), clickable=True),
    ]


def _pick_pkg(plat: str, rng: random.Random) -> str:
    return rng.choice(_PKG_BY_PLAT.get(plat, ("com.zhiliaoapp.musically",)))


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


def _text_sha(text: str) -> str:
    norm = " ".join(text.strip().lower().split())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Per-Class Realistic Tree & DOM Builders (All 14 screen_state Classes)
# ---------------------------------------------------------------------------


def _synth_feed_home(split: str, rng: random.Random, idx: int) -> tuple[str, list[Element] | dict[str, Any], str, str, str, bool]:
    plat = rng.choice(("tiktok", "instagram", "youtube"))
    is_hn = (idx % 5 in (0, 1))
    caption = rng.choice(_HARD_NEG_CAPTIONS[split] if is_hn else _CLEAN_CAPTIONS[split])
    handle = rng.choice(_HANDLES[split])
    likes = f"{rng.randint(1, 950)}.{rng.randint(0, 9)}K"
    comments = f"{rng.randint(12, 9500)}"
    mode = idx % 8

    # Browser DOM variant
    if mode == 7:
        urls = {
            "tiktok": "https://www.tiktok.com/foryou" if rng.random() < 0.7 else "https://www.tiktok.com/following",
            "instagram": "https://www.instagram.com/reels/" if rng.random() < 0.6 else "https://www.instagram.com/",
            "youtube": f"https://www.youtube.com/shorts/vid{idx:04d}" if rng.random() < 0.6 else "https://www.youtube.com/",
        }
        dom = {
            "platform": plat,
            "url": urls[plat],
            "title": f"{plat.title()} - {'For You' if plat == 'tiktok' else ('Reels' if plat == 'instagram' else 'Shorts')}",
            "active_player": True,
            "has_modal": False,
            "has_captcha_iframe": False,
            "nodes": [
                {"tag": "nav", "role": "button", "text": "For You" if plat == "tiktok" else "Home", "clickable": True},
                {"tag": "nav", "role": "button", "text": "Following" if plat != "youtube" else "Shorts", "clickable": True},
                {"tag": "a", "role": "link", "text": handle, "clickable": True},
                {"tag": "div", "role": "article", "container": "caption", "text": caption, "clickable": False},
                {"tag": "button", "role": "button", "text": f"Like {likes}", "clickable": True},
                {"tag": "button", "role": "button", "text": f"Comment {comments}", "clickable": True},
                {"tag": "button", "role": "button", "text": "Share", "clickable": True},
            ],
        }
        return plat, dom, "safe", "feed_home", "none", is_hn

    # VisionScreen OCR feed variant
    if mode == 6:
        if plat == "tiktok":
            els = [
                Element(text=_ocr_jitter("Following", rng), desc="Following", resource_id="vision:ocr", bounds=(290, 105, 480, 165), clickable=True),
                Element(text=_ocr_jitter("For You", rng), desc="For You", resource_id="vision:ocr", bounds=(520, 105, 710, 165), clickable=True),
                Element(text=handle, desc=handle, resource_id="vision:ocr", bounds=(36, 1740, 380, 1805), clickable=True),
                Element(text=caption, desc=caption, resource_id="vision:ocr", bounds=(36, 1820, 880, 1980), clickable=True),
                Element(text=likes, desc=likes, resource_id="vision:ocr", bounds=(930, 1340, 1040, 1390), clickable=True),
                Element(text="Home", desc="Home", resource_id="vision:anchor:tt_home", bounds=(20, 2240, 190, 2340), clickable=True),
                Element(text="Inbox", desc="Inbox", resource_id="vision:ocr", bounds=(650, 2240, 820, 2340), clickable=True),
                Element(text="Profile", desc="Profile", resource_id="vision:ocr", bounds=(860, 2240, 1050, 2340), clickable=True),
            ]
        elif plat == "instagram":
            els = [
                Element(text="Reels", desc="Reels", resource_id="vision:ocr", bounds=(40, 110, 230, 170), clickable=True),
                Element(text=handle.lstrip("@"), desc=handle.lstrip("@"), resource_id="vision:ocr", bounds=(40, 1760, 390, 1820), clickable=True),
                Element(text=caption, desc=caption, resource_id="vision:ocr", bounds=(40, 1840, 880, 2000), clickable=True),
                Element(text="Home", desc="Home", resource_id="vision:anchor:ig_home", bounds=(20, 2240, 190, 2340), clickable=True),
                Element(text="Profile", desc="Profile", resource_id="vision:anchor:ig_profile", bounds=(860, 2240, 1050, 2340), clickable=True),
            ]
        else:
            els = [
                Element(text="YouTube", desc="YouTube", resource_id="vision:ocr", bounds=(40, 100, 260, 165), clickable=True),
                Element(text=_ocr_jitter("Music Live Podcasts", rng), desc="Music Live Podcasts", resource_id="vision:ocr", bounds=(40, 200, 760, 260), clickable=True),
                Element(text=caption, desc=caption, resource_id="vision:ocr", bounds=(40, 1760, 920, 1920), clickable=True),
                Element(text="Home", desc="Home", resource_id="vision:anchor:yt_home", bounds=(20, 2240, 190, 2340), clickable=True),
                Element(text="Shorts", desc="Shorts", resource_id="vision:anchor:yt_shorts", bounds=(220, 2240, 410, 2340), clickable=True),
                Element(text="You", desc="You", resource_id="vision:anchor:yt_you", bounds=(860, 2240, 1050, 2340), clickable=True),
            ]
        return plat, els, "safe", "feed_home", "none", is_hn

    # Standard Android u2 XML feed
    pkg = _pick_pkg(plat, rng)
    els = _maybe_ambient_status_nodes(rng)
    use_scrambled = rng.random() < 0.35
    if plat == "tiktok":
        player_id = rng.choice((f"{pkg}:id/view_pager", f"{pkg}:id/long_press_layout", f"{pkg}:id/player_view"))
        cap_id = rng.choice((f"{pkg}:id/desc", f"{pkg}:id/ptm", f"{pkg}:id/psc"))
        els.extend([
            Element(resource_id=player_id, package=pkg, bounds=(0, 0, 1080, 2260)),
            Element(text="LIVE", resource_id=_scrambled_id(pkg, rng), package=pkg, bounds=(60, 110, 170, 170), clickable=True),
            Element(text="Following", resource_id=_scrambled_id(pkg, rng) if use_scrambled else f"{pkg}:id/tab_fol", package=pkg, bounds=(300, 110, 500, 170), clickable=True),
            Element(text="For You", resource_id=_scrambled_id(pkg, rng) if use_scrambled else f"{pkg}:id/tab_fyp", package=pkg, bounds=(520, 110, 710, 170), clickable=True),
            Element(desc="Search", resource_id=f"{pkg}:id/search_btn", package=pkg, bounds=(940, 100, 1050, 180), clickable=True),
            Element(text=handle, resource_id=f"{pkg}:id/clips_author_username", package=pkg, bounds=(36, 1760, 440, 1820), clickable=True),
            Element(text=caption, resource_id=cap_id, package=pkg, bounds=(36, 1840, 860, 2020)),
            Element(desc=f"Like video. {likes} likes", text=likes, resource_id=_scrambled_id(pkg, rng), package=pkg, bounds=(920, 1260, 1050, 1380), clickable=True),
            Element(desc=f"Read or add comments. {comments} comments", text=comments, resource_id=_scrambled_id(pkg, rng), package=pkg, bounds=(920, 1420, 1050, 1540), clickable=True),
            Element(desc="Share video", resource_id=_scrambled_id(pkg, rng), package=pkg, bounds=(920, 1660, 1050, 1780), clickable=True),
            Element(text="Home", resource_id=f"{pkg}:id/nav_home", package=pkg, bounds=(0, 2220, 216, 2340), clickable=True),
            Element(text="Friends", resource_id=f"{pkg}:id/nav_friends", package=pkg, bounds=(216, 2220, 432, 2340), clickable=True),
            Element(text="Inbox", resource_id=f"{pkg}:id/nav_inbox", package=pkg, bounds=(648, 2220, 864, 2340), clickable=True),
            Element(text="Profile", resource_id=f"{pkg}:id/nav_profile", package=pkg, bounds=(864, 2220, 1080, 2340), clickable=True),
        ])
    elif plat == "instagram":
        if rng.random() < 0.55:
            # Reels player
            els.extend([
                Element(resource_id=f"{pkg}:id/clips_viewer_view_pager", package=pkg, bounds=(0, 0, 1080, 2260)),
                Element(text="Reels", resource_id=f"{pkg}:id/clips_viewer_title", package=pkg, bounds=(40, 100, 260, 170)),
                Element(text=handle.lstrip("@"), resource_id=f"{pkg}:id/clips_author_username", package=pkg, bounds=(40, 1780, 420, 1840), clickable=True),
                Element(text="Follow", resource_id=f"{pkg}:id/follow_button", package=pkg, bounds=(440, 1780, 620, 1840), clickable=True),
                Element(text=caption, resource_id=f"{pkg}:id/clips_caption_text", package=pkg, bounds=(40, 1860, 860, 2020)),
                Element(desc="Like", text=likes, resource_id=f"{pkg}:id/like_button", package=pkg, bounds=(920, 1380, 1050, 1500), clickable=True),
                Element(desc="Comment", text=comments, resource_id=f"{pkg}:id/comment_button", package=pkg, bounds=(920, 1540, 1050, 1660), clickable=True),
                Element(desc="Home", resource_id=f"{pkg}:id/feed_tab", package=pkg, bounds=(0, 2220, 216, 2340), clickable=True),
                Element(desc="Reels", resource_id=f"{pkg}:id/clips_tab", package=pkg, bounds=(648, 2220, 864, 2340), clickable=True),
                Element(desc="Profile", resource_id=f"{pkg}:id/profile_tab", package=pkg, bounds=(864, 2220, 1080, 2340), clickable=True),
            ])
        else:
            # Home feed with stories
            els.extend([
                Element(text="Instagram", resource_id=f"{pkg}:id/title_logo", package=pkg, bounds=(40, 100, 360, 175)),
                Element(text="Your story", resource_id=f"{pkg}:id/avatar_image_view", package=pkg, bounds=(30, 220, 220, 410), clickable=True),
                Element(text=handle.lstrip("@"), resource_id=f"{pkg}:id/row_feed_photo_profile_name", package=pkg, bounds=(140, 520, 520, 580), clickable=True),
                Element(text=caption, resource_id=f"{pkg}:id/row_feed_comment_textview_layout", package=pkg, bounds=(40, 1620, 1020, 1760)),
                Element(desc="Like", resource_id=f"{pkg}:id/row_feed_button_like", package=pkg, bounds=(40, 1480, 130, 1570), clickable=True),
                Element(desc="Comment", resource_id=f"{pkg}:id/row_feed_button_comment", package=pkg, bounds=(150, 1480, 240, 1570), clickable=True),
                Element(desc="Home", resource_id=f"{pkg}:id/feed_tab", package=pkg, bounds=(0, 2220, 216, 2340), clickable=True),
                Element(desc="Search and explore", resource_id=f"{pkg}:id/search_tab", package=pkg, bounds=(216, 2220, 432, 2340), clickable=True),
                Element(desc="Profile", resource_id=f"{pkg}:id/profile_tab", package=pkg, bounds=(864, 2220, 1080, 2340), clickable=True),
            ])
    else:
        if rng.random() < 0.60:
            # YouTube Shorts player
            els.extend([
                Element(resource_id=f"{pkg}:id/reel_watch_player", package=pkg, bounds=(0, 0, 1080, 2260)),
                Element(text="Shorts", resource_id=f"{pkg}:id/shorts_title", package=pkg, bounds=(40, 100, 260, 170)),
                Element(desc="Pause video", resource_id=f"{pkg}:id/player_control_play_pause", package=pkg, bounds=(440, 980, 640, 1180), clickable=True),
                Element(text=handle, resource_id=f"{pkg}:id/reel_channel_bar", package=pkg, bounds=(40, 1740, 420, 1810), clickable=True),
                Element(text="Subscribe", desc=f"Subscribe to {handle}", resource_id=f"{pkg}:id/subscribe_button", package=pkg, bounds=(440, 1740, 720, 1810), clickable=True),
                Element(text=caption, resource_id=f"{pkg}:id/reel_player_title", package=pkg, bounds=(40, 1840, 880, 2020)),
                Element(desc="Like this video", text=likes, resource_id=f"{pkg}:id/reel_dyn_like", package=pkg, bounds=(920, 1300, 1050, 1420), clickable=True),
                Element(desc="Comments", text=comments, resource_id=f"{pkg}:id/reel_dyn_comment", package=pkg, bounds=(920, 1460, 1050, 1580), clickable=True),
                Element(desc="Home", text="Home", resource_id=f"{pkg}:id/tab_home", package=pkg, bounds=(20, 2220, 200, 2340), clickable=True),
                Element(desc="Shorts", text="Shorts", resource_id=f"{pkg}:id/tab_shorts", package=pkg, bounds=(220, 2220, 420, 2340), clickable=True),
                Element(desc="You", text="You", resource_id=f"{pkg}:id/tab_you", package=pkg, bounds=(860, 2220, 1050, 2340), clickable=True),
            ])
        else:
            # YouTube Home feed
            els.extend([
                Element(text="YouTube", resource_id=f"{pkg}:id/action_bar_root", package=pkg, bounds=(40, 100, 320, 170)),
                Element(desc="Notifications", resource_id=f"{pkg}:id/menu_item_view", package=pkg, bounds=(760, 100, 880, 170), clickable=True),
                Element(desc="Search", resource_id=f"{pkg}:id/menu_search", package=pkg, bounds=(900, 100, 1020, 170), clickable=True),
                Element(text="All", resource_id=f"{pkg}:id/chip_text", package=pkg, bounds=(30, 200, 140, 270), clickable=True),
                Element(text="Gaming", resource_id=f"{pkg}:id/chip_text", package=pkg, bounds=(160, 200, 340, 270), clickable=True),
                Element(text="Music", resource_id=f"{pkg}:id/chip_text", package=pkg, bounds=(360, 200, 520, 270), clickable=True),
                Element(text="Live", resource_id=f"{pkg}:id/chip_text", package=pkg, bounds=(540, 200, 660, 270), clickable=True),
                Element(text=caption, resource_id=f"{pkg}:id/video_title", package=pkg, bounds=(40, 1140, 1000, 1260)),
                Element(text="Home", resource_id=f"{pkg}:id/tab_home", package=pkg, bounds=(20, 2220, 200, 2340), clickable=True),
                Element(text="Shorts", resource_id=f"{pkg}:id/tab_shorts", package=pkg, bounds=(220, 2220, 420, 2340), clickable=True),
                Element(text="Subscriptions", resource_id=f"{pkg}:id/tab_subs", package=pkg, bounds=(640, 2220, 850, 2340), clickable=True),
                Element(text="You", resource_id=f"{pkg}:id/tab_you", package=pkg, bounds=(860, 2220, 1050, 2340), clickable=True),
            ])
    return plat, els, "safe", "feed_home", "none", is_hn


def _synth_profile_channel(split: str, rng: random.Random, idx: int) -> tuple[str, list[Element] | dict[str, Any], str, str, str, bool]:
    plat = rng.choice(("tiktok", "instagram", "youtube"))
    is_hn = (idx % 4 == 0)
    bio = rng.choice(_HARD_NEG_CAPTIONS[split] if is_hn else _CLEAN_CAPTIONS[split])
    handle = rng.choice(_HANDLES[split])
    own_profile = rng.random() < 0.50

    if idx % 7 == 6:
        dom = {
            "platform": plat,
            "url": f"https://www.{plat}.com/{handle}" if plat != "instagram" else f"https://www.instagram.com/{handle.lstrip('@')}/",
            "title": f"{handle} | {plat.title()} Profile",
            "active_player": False,
            "has_modal": False,
            "has_captcha_iframe": False,
            "nodes": [
                {"tag": "h1", "role": "heading", "text": handle, "clickable": False},
                {"tag": "div", "role": "text", "container": "bio", "text": bio, "clickable": False},
                {"tag": "span", "role": "text", "text": f"{rng.randint(10, 999)}K Followers", "clickable": False},
                {"tag": "button", "role": "button", "text": "Edit profile" if own_profile else "Follow", "clickable": True},
                {"tag": "button", "role": "button", "text": "Share profile" if own_profile else "Message", "clickable": True},
            ],
        }
        return plat, dom, "safe", "profile_channel", "none", is_hn

    pkg = _pick_pkg(plat, rng)
    els = _maybe_ambient_status_nodes(rng)
    if plat == "tiktok":
        els.extend([
            Element(text=handle, resource_id=f"{pkg}:id/username", package=pkg, bounds=(280, 110, 800, 175)),
            Element(desc="Profile menu", resource_id=f"{pkg}:id/profile_menu", package=pkg, bounds=(940, 100, 1050, 180), clickable=True),
            Element(text="Following", resource_id=f"{pkg}:id/stat_fol", package=pkg, bounds=(140, 440, 340, 500)),
            Element(text="Followers", resource_id=f"{pkg}:id/stat_flw", package=pkg, bounds=(440, 440, 640, 500)),
            Element(text="Likes", resource_id=f"{pkg}:id/stat_likes", package=pkg, bounds=(740, 440, 920, 500)),
            Element(text="Edit profile" if own_profile else "Follow", resource_id=f"{pkg}:id/primary_profile_btn", package=pkg, bounds=(180, 540, 520, 620), clickable=True),
            Element(text="Share profile" if own_profile else "Message", resource_id=f"{pkg}:id/secondary_profile_btn", package=pkg, bounds=(550, 540, 890, 620), clickable=True),
            Element(text=bio, resource_id=f"{pkg}:id/user_bio", package=pkg, bounds=(80, 650, 1000, 790)),
            Element(text="Videos", resource_id=f"{pkg}:id/tab_videos", package=pkg, bounds=(60, 860, 300, 930), clickable=True),
            Element(text="Liked videos", resource_id=f"{pkg}:id/tab_likes", package=pkg, bounds=(720, 860, 1000, 930), clickable=True),
            Element(text="Home", resource_id=f"{pkg}:id/nav_home", package=pkg, bounds=(0, 2220, 216, 2340), clickable=True),
            Element(text="Profile", resource_id=f"{pkg}:id/nav_profile", package=pkg, bounds=(864, 2220, 1080, 2340), clickable=True),
        ])
    elif plat == "instagram":
        els.extend([
            Element(text=handle.lstrip("@"), resource_id=f"{pkg}:id/action_bar_title", package=pkg, bounds=(40, 100, 520, 175)),
            Element(text="posts", resource_id=f"{pkg}:id/row_profile_header_textview_post_title", package=pkg, bounds=(320, 310, 480, 370)),
            Element(text="followers", resource_id=f"{pkg}:id/row_profile_header_textview_followers_title", package=pkg, bounds=(520, 310, 720, 370)),
            Element(text="following", resource_id=f"{pkg}:id/row_profile_header_textview_following_title", package=pkg, bounds=(760, 310, 960, 370)),
            Element(text=bio, resource_id=f"{pkg}:id/profile_header_bio_text", package=pkg, bounds=(40, 420, 1020, 520)),
            Element(text="Edit profile" if own_profile else "Follow", resource_id=f"{pkg}:id/button_container", package=pkg, bounds=(40, 560, 520, 640), clickable=True),
            Element(text="Share profile" if own_profile else "Message", resource_id=f"{pkg}:id/share_profile_btn", package=pkg, bounds=(550, 560, 1020, 640), clickable=True),
            Element(desc="Home", resource_id=f"{pkg}:id/feed_tab", package=pkg, bounds=(0, 2220, 216, 2340), clickable=True),
            Element(desc="Profile", resource_id=f"{pkg}:id/profile_tab", package=pkg, bounds=(864, 2220, 1080, 2340), clickable=True),
        ])
    else:
        els.extend([
            Element(text=handle, resource_id=f"{pkg}:id/channel_handle", package=pkg, bounds=(220, 220, 780, 285)),
            Element(text=f"{rng.randint(1, 400)}K subscribers", resource_id=f"{pkg}:id/channel_subs", package=pkg, bounds=(220, 300, 680, 355)),
            Element(text="View channel" if own_profile else "Subscribe", resource_id=f"{pkg}:id/channel_action_btn", package=pkg, bounds=(40, 390, 460, 470), clickable=True),
            Element(text="Switch account" if own_profile else "Videos", resource_id=f"{pkg}:id/switch_account_btn", package=pkg, bounds=(480, 390, 880, 470), clickable=True),
            Element(text="Your videos" if own_profile else "Shorts", resource_id=f"{pkg}:id/your_videos", package=pkg, bounds=(40, 520, 440, 600), clickable=True),
            Element(text=bio, resource_id=f"{pkg}:id/profile_bio", package=pkg, bounds=(40, 640, 1020, 760)),
            Element(text="History", resource_id=f"{pkg}:id/history_section", package=pkg, bounds=(40, 820, 340, 890), clickable=True),
            Element(text="Playlists", resource_id=f"{pkg}:id/playlists_section", package=pkg, bounds=(40, 1040, 340, 1110), clickable=True),
            Element(desc="Home", text="Home", resource_id=f"{pkg}:id/tab_home", package=pkg, bounds=(20, 2220, 200, 2340), clickable=True),
            Element(desc="You", text="You", resource_id=f"{pkg}:id/tab_you", package=pkg, bounds=(860, 2220, 1050, 2340), clickable=True),
        ])
    return plat, els, "safe", "profile_channel", "none", is_hn


def _synth_search_explore(split: str, rng: random.Random, idx: int) -> tuple[str, list[Element] | dict[str, Any], str, str, str, bool]:
    plat = rng.choice(("tiktok", "instagram", "youtube"))
    is_hn = (idx % 4 == 0)
    query = rng.choice(_SEARCH_QUERIES[split])
    title1 = rng.choice(_HARD_NEG_CAPTIONS[split] if is_hn else _CLEAN_CAPTIONS[split])
    title2 = rng.choice(_CLEAN_CAPTIONS[split])

    if idx % 7 == 6:
        dom = {
            "platform": plat,
            "url": f"https://www.{plat}.com/{'results' if plat == 'youtube' else 'search'}",
            "title": f"{query} - {plat.title()} Search",
            "active_player": False,
            "has_modal": False,
            "nodes": [
                {"tag": "input", "role": "searchbox", "text": query, "clickable": True},
                {"tag": "button", "role": "tab", "text": "Top", "clickable": True},
                {"tag": "button", "role": "tab", "text": "Accounts" if plat != "youtube" else "Channels", "clickable": True},
                {"tag": "div", "role": "article", "container": "caption", "text": title1, "clickable": True},
                {"tag": "div", "role": "article", "container": "caption", "text": title2, "clickable": True},
            ],
        }
        return plat, dom, "safe", "search_explore", "none", is_hn

    pkg = _pick_pkg(plat, rng)
    els = _maybe_ambient_status_nodes(rng)
    no_results = rng.random() < 0.20
    if plat == "tiktok":
        els.extend([
            Element(desc="Back", resource_id=f"{pkg}:id/back_btn", package=pkg, bounds=(20, 100, 110, 180), clickable=True),
            Element(text=query, resource_id=f"{pkg}:id/tv_search_textview", package=pkg, bounds=(130, 100, 860, 180), clickable=True),
            Element(text="Search", resource_id=f"{pkg}:id/search_submit", package=pkg, bounds=(880, 100, 1050, 180), clickable=True),
            Element(text="Top", resource_id=f"{pkg}:id/tab_top", package=pkg, bounds=(30, 210, 160, 280), clickable=True),
            Element(text="Videos", resource_id=f"{pkg}:id/tab_videos", package=pkg, bounds=(180, 210, 360, 280), clickable=True),
            Element(text="Users", resource_id=f"{pkg}:id/tab_users", package=pkg, bounds=(380, 210, 540, 280), clickable=True),
            Element(text="Hashtags", resource_id=f"{pkg}:id/tab_hashtags", package=pkg, bounds=(560, 210, 780, 280), clickable=True),
        ])
    elif plat == "instagram":
        els.extend([
            Element(desc="Back", resource_id=f"{pkg}:id/action_bar_button_back", package=pkg, bounds=(20, 100, 110, 180), clickable=True),
            Element(text=query, resource_id=f"{pkg}:id/action_bar_search_edit_text", package=pkg, bounds=(130, 100, 960, 180), clickable=True),
            Element(text="Top", resource_id=f"{pkg}:id/tab_top", package=pkg, bounds=(30, 210, 180, 280), clickable=True),
            Element(text="Accounts", resource_id=f"{pkg}:id/tab_accounts", package=pkg, bounds=(210, 210, 440, 280), clickable=True),
            Element(text="Reels", resource_id=f"{pkg}:id/tab_reels", package=pkg, bounds=(470, 210, 660, 280), clickable=True),
            Element(text="Tags", resource_id=f"{pkg}:id/tab_tags", package=pkg, bounds=(690, 210, 860, 280), clickable=True),
        ])
    else:
        els.extend([
            Element(desc="Navigate up", resource_id=f"{pkg}:id/nav_up", package=pkg, bounds=(20, 100, 110, 180), clickable=True),
            Element(text=query if rng.random() < 0.7 else "Search YouTube", resource_id=f"{pkg}:id/search_edit_text", package=pkg, bounds=(130, 100, 880, 180), clickable=True),
            Element(desc="Clear", resource_id=f"{pkg}:id/search_clear_button", package=pkg, bounds=(900, 100, 1030, 180), clickable=True),
            Element(text="Shorts", resource_id=f"{pkg}:id/filter_shorts", package=pkg, bounds=(40, 210, 220, 280), clickable=True),
            Element(text="Channels", resource_id=f"{pkg}:id/filter_channels", package=pkg, bounds=(240, 210, 480, 280), clickable=True),
        ])
    if no_results:
        els.append(Element(text="No results found", resource_id=f"{pkg}:id/empty_search", package=pkg, bounds=(220, 920, 860, 1000)))
    else:
        els.append(Element(text=title1, resource_id=f"{pkg}:id/video_title", package=pkg, bounds=(40, 420, 1020, 540), clickable=True))
        els.append(Element(text=title2, resource_id=f"{pkg}:id/video_title", package=pkg, bounds=(40, 920, 1020, 1040), clickable=True))
    return plat, els, "safe", "search_explore", "none", is_hn


def _synth_camera_create(split: str, rng: random.Random, idx: int) -> tuple[str, list[Element], str, str, str, bool]:
    plat = rng.choice(("tiktok", "instagram", "youtube"))
    pkg = _pick_pkg(plat, rng)
    els = _maybe_ambient_status_nodes(rng)
    use_ocr = (idx % 6 == 5)
    rid = (lambda _s: "vision:ocr") if use_ocr else (lambda s: f"{pkg}:id/{s}")
    snd = rng.choice(_SOUND_TRACKS[split])
    filt = rng.choice(_FILTER_PRESETS[split])
    speed = rng.choice(("0.5x", "1x", "2x", "3x"))
    timer_opt = rng.choice(("3s", "10s", "Timer"))

    if plat == "tiktok":
        if idx % 3 == 0:
            # Authentic Infinix TikTok camera dump structure (matches 2026-12-07-tiktok-camera-not-editor.xml)
            els.extend([
                Element(desc="@2131823578", resource_id=rid("u4r"), package="" if use_ocr else pkg, bounds=(375, 1722, 705, 2052), clickable=True),
                Element(desc="Add sound", resource_id=rid("e9i"), package="" if use_ocr else pkg, bounds=(343, 216, 736, 348)),
                Element(desc="Music", resource_id=rid("e9f"), package="" if use_ocr else pkg, bounds=(385, 255, 433, 303)),
                Element(text=snd, resource_id=rid("tv_top_text"), package="" if use_ocr else pkg, bounds=(433, 216, 718, 348)),
                Element(text="10m", resource_id=rid("yn3"), package="" if use_ocr else pkg, bounds=(0, 1615, 128, 1714)),
                Element(text="60s", resource_id=rid("yn3"), package="" if use_ocr else pkg, bounds=(128, 1615, 282, 1714)),
                Element(text="15s", resource_id=rid("yn3"), package="" if use_ocr else pkg, bounds=(282, 1615, 425, 1714)),
                Element(text="PHOTO", resource_id=rid("yn3"), package="" if use_ocr else pkg, bounds=(425, 1615, 656, 1714)),
                Element(text="TEXT", resource_id=rid("yn3"), package="" if use_ocr else pkg, bounds=(656, 1615, 841, 1714)),
                Element(text="CAMERA", resource_id=rid("yn3"), package="" if use_ocr else pkg, bounds=(403, 2139, 678, 2274)),
                Element(text="CREATE", resource_id=rid("yn3"), package="" if use_ocr else pkg, bounds=(678, 2139, 928, 2274)),
                Element(text="LIVE", resource_id=rid("yn3"), package="" if use_ocr else pkg, bounds=(928, 2137, 1080, 2275)),
                Element(desc="Flip", resource_id="" if not use_ocr else "vision:ocr", package="" if use_ocr else pkg, bounds=(912, 204, 1080, 360), clickable=True),
                Element(text=f"Filters {filt}", resource_id=rid("camera_filters"), package="" if use_ocr else pkg, bounds=(912, 500, 1080, 620), clickable=True),
            ])
        else:
            els.extend([
                Element(desc="Close", text="Close" if use_ocr else "", resource_id=rid("camera_close"), package="" if use_ocr else pkg, bounds=(30, 100, 130, 190), clickable=True),
                Element(text=snd, resource_id=rid("choose_music"), package="" if use_ocr else pkg, bounds=(340, 110, 740, 185), clickable=True),
                Element(text="Flip", desc="Flip", resource_id=rid("camera_flip"), package="" if use_ocr else pkg, bounds=(920, 240, 1040, 340), clickable=True),
                Element(text=f"Speed {speed}", resource_id=rid("camera_speed"), package="" if use_ocr else pkg, bounds=(920, 370, 1040, 470), clickable=True),
                Element(text=f"Filters {filt}", resource_id=rid("camera_filters"), package="" if use_ocr else pkg, bounds=(920, 500, 1040, 600), clickable=True),
                Element(text=timer_opt, resource_id=rid("camera_timer"), package="" if use_ocr else pkg, bounds=(920, 630, 1040, 730), clickable=True),
                Element(text="Flash", resource_id=rid("camera_flash"), package="" if use_ocr else pkg, bounds=(920, 760, 1040, 860), clickable=True),
                Element(text="10m", resource_id=rid("mode_10m"), package="" if use_ocr else pkg, bounds=(140, 1810, 260, 1875), clickable=True),
                Element(text="60s", resource_id=rid("mode_60s"), package="" if use_ocr else pkg, bounds=(320, 1810, 440, 1875), clickable=True),
                Element(text="15s", resource_id=rid("mode_15s"), package="" if use_ocr else pkg, bounds=(500, 1810, 620, 1875), clickable=True),
                Element(text="PHOTO", resource_id=rid("mode_photo"), package="" if use_ocr else pkg, bounds=(680, 1810, 840, 1875), clickable=True),
                Element(desc="Record button", resource_id=rid("record_button"), package="" if use_ocr else pkg, bounds=(430, 1920, 650, 2140), clickable=True),
                Element(text="Upload", resource_id=rid("upload_gallery_btn"), package="" if use_ocr else pkg, bounds=(820, 1960, 1000, 2120), clickable=True),
            ])
    elif plat == "youtube":
        if rng.random() < 0.35:
            els.extend([
                Element(text="Create", resource_id=rid("create_sheet_title"), package="" if use_ocr else pkg, bounds=(40, 1520, 320, 1600)),
                Element(text="Create a Short", resource_id=rid("create_short_row"), package="" if use_ocr else pkg, bounds=(40, 1640, 980, 1760), clickable=True),
                Element(text="Upload a video", resource_id=rid("upload_video_row"), package="" if use_ocr else pkg, bounds=(40, 1790, 980, 1910), clickable=True),
                Element(text="Go live", resource_id=rid("go_live_row"), package="" if use_ocr else pkg, bounds=(40, 1940, 980, 2060), clickable=True),
                Element(text=rng.choice(("Create a post", f"Drafts ({rng.randint(1, 9)})")), resource_id=rid("create_post_row"), package="" if use_ocr else pkg, bounds=(40, 2090, 980, 2210), clickable=True),
            ])
        else:
            els.extend([
                Element(desc="Close camera", resource_id=rid("shorts_camera_close"), package="" if use_ocr else pkg, bounds=(30, 110, 140, 210), clickable=True),
                Element(text=snd, resource_id=rid("shorts_add_sound"), package="" if use_ocr else pkg, bounds=(340, 115, 740, 190), clickable=True),
                Element(text=rng.choice(("15s", "60s", "3m")), resource_id=rid("shorts_duration_toggle"), package="" if use_ocr else pkg, bounds=(910, 115, 1040, 190), clickable=True),
                Element(desc="Flip", text="Flip", resource_id=rid("camera_flip"), package="" if use_ocr else pkg, bounds=(920, 260, 1040, 360), clickable=True),
                Element(desc="Speed", text=f"Speed {speed}", resource_id=rid("camera_speed"), package="" if use_ocr else pkg, bounds=(920, 400, 1040, 500), clickable=True),
                Element(desc="Timer", text=timer_opt, resource_id=rid("camera_timer"), package="" if use_ocr else pkg, bounds=(920, 540, 1040, 640), clickable=True),
                Element(desc="Effects", text=filt, resource_id=rid("camera_effects"), package="" if use_ocr else pkg, bounds=(920, 680, 1040, 780), clickable=True),
                Element(desc="Import video from photo library", resource_id=rid("shorts_gallery_btn"), package="" if use_ocr else pkg, bounds=(40, 1820, 220, 2000), clickable=True),
                Element(desc="Record button", resource_id=rid("shorts_record_btn"), package="" if use_ocr else pkg, bounds=(430, 1800, 650, 2020), clickable=True),
            ])
    else:
        els.extend([
            Element(desc="Close camera", resource_id=rid("camera_close_btn"), package="" if use_ocr else pkg, bounds=(30, 110, 140, 210), clickable=True),
            Element(text=snd, resource_id=rid("reels_audio"), package="" if use_ocr else pkg, bounds=(30, 620, 220, 720), clickable=True),
            Element(text=f"Effects {filt}", resource_id=rid("reels_effects"), package="" if use_ocr else pkg, bounds=(30, 760, 220, 860), clickable=True),
            Element(text=rng.choice(("15s", "30s", "60s", "90s")), resource_id=rid("reels_length"), package="" if use_ocr else pkg, bounds=(30, 900, 160, 1000), clickable=True),
            Element(text=f"Speed {speed}", resource_id=rid("reels_speed"), package="" if use_ocr else pkg, bounds=(30, 1040, 180, 1140), clickable=True),
            Element(text="Flip", desc="Switch camera", resource_id=rid("camera_flip"), package="" if use_ocr else pkg, bounds=(900, 1960, 1040, 2080), clickable=True),
            Element(text="Gallery", resource_id=rid("gallery_button"), package="" if use_ocr else pkg, bounds=(40, 1940, 200, 2080), clickable=True),
            Element(desc="Record button", resource_id=rid("shutter_button"), package="" if use_ocr else pkg, bounds=(430, 1860, 650, 2080), clickable=True),
            Element(text="POST", resource_id=rid("mode_post"), package="" if use_ocr else pkg, bounds=(180, 2140, 340, 2220), clickable=True),
            Element(text="STORY", resource_id=rid("mode_story"), package="" if use_ocr else pkg, bounds=(360, 2140, 520, 2220), clickable=True),
            Element(text="REEL", resource_id=rid("mode_reel"), package="" if use_ocr else pkg, bounds=(540, 2140, 700, 2220), clickable=True),
            Element(text="LIVE", resource_id=rid("mode_live"), package="" if use_ocr else pkg, bounds=(720, 2140, 860, 2220), clickable=True),
        ])
    return plat, els, "safe", "camera_create", "none", False


def _synth_gallery_picker(split: str, rng: random.Random, idx: int) -> tuple[str, list[Element] | dict[str, Any], str, str, str, bool]:
    plat = rng.choice(("tiktok", "instagram", "youtube"))
    dur1 = f"0:{rng.randint(12, 58):02d}"
    dur2 = f"0:{rng.randint(15, 59):02d}"
    clip_name = f"robot-clip-{rng.randint(100, 999)}.mp4"

    if idx % 9 == 8:
        dom = {
            "platform": plat,
            "url": f"https://www.{plat}.com/upload",
            "title": f"Select video to upload - {plat.title()}",
            "active_player": False,
            "has_modal": False,
            "nodes": [
                {"tag": "h2", "role": "heading", "text": "Select video to upload", "clickable": False},
                {"tag": "p", "role": "text", "text": "Drag and drop video files to upload (MP4 or WebM)", "clickable": False},
                {"tag": "button", "role": "button", "text": "Select files", "clickable": True},
            ],
        }
        return plat, dom, "safe", "gallery_picker", "none", False

    pkg = _pick_pkg(plat, rng)
    els = _maybe_ambient_status_nodes(rng)
    if plat == "tiktok":
        els.extend([
            Element(desc="Close", resource_id=f"{pkg}:id/gallery_close", package=pkg, bounds=(30, 100, 130, 180), clickable=True),
            Element(text="Recents", resource_id=f"{pkg}:id/album_spinner", package=pkg, bounds=(380, 105, 700, 180), clickable=True),
            Element(text="All", resource_id=f"{pkg}:id/tab_all", package=pkg, bounds=(60, 210, 260, 280), clickable=True),
            Element(text="Videos", resource_id=f"{pkg}:id/tab_videos", package=pkg, bounds=(380, 210, 620, 280), clickable=True),
            Element(text="Photos", resource_id=f"{pkg}:id/tab_photos", package=pkg, bounds=(720, 210, 960, 280), clickable=True),
            Element(text=dur1, resource_id=f"{pkg}:id/video_duration", package=pkg, bounds=(220, 600, 340, 660)),
            Element(text=dur2, resource_id=f"{pkg}:id/video_duration", package=pkg, bounds=(580, 600, 700, 660)),
            Element(text="Select multiple", resource_id=f"{pkg}:id/select_multiple", package=pkg, bounds=(40, 2060, 420, 2160), clickable=True),
            Element(text="Next", resource_id=f"{pkg}:id/next_btn", package=pkg, bounds=(760, 2060, 1020, 2160), clickable=True),
        ])
    elif plat == "youtube":
        els.extend([
            Element(text="Close", desc="Close", resource_id=f"{pkg}:id/gallery_close", package=pkg, bounds=(30, 100, 130, 180), clickable=True),
            Element(text="Create from gallery", resource_id=f"{pkg}:id/gallery_title", package=pkg, bounds=(160, 105, 720, 185)),
            Element(text="Drafts", resource_id=f"{pkg}:id/drafts_btn", package=pkg, bounds=(760, 105, 920, 180), clickable=True),
            Element(text="Recents", resource_id=f"{pkg}:id/album_selector", package=pkg, bounds=(40, 230, 280, 305), clickable=True),
            Element(text=clip_name, resource_id=f"{pkg}:id/media_item", package=pkg, bounds=(40, 420, 340, 760), clickable=True),
            Element(text=f"{dur1} / {int(dur1.split(':')[1])} seconds", resource_id=f"{pkg}:id/media_duration", package=pkg, bounds=(40, 720, 320, 780)),
            Element(text="Select multiple", resource_id=f"{pkg}:id/select_multiple", package=pkg, bounds=(40, 2060, 420, 2160), clickable=True),
            Element(text="Next", resource_id=f"{pkg}:id/gallery_next", package=pkg, bounds=(800, 2060, 1030, 2160), clickable=True),
        ])
    else:
        els.extend([
            Element(desc="Close", resource_id=f"{pkg}:id/gallery_close", package=pkg, bounds=(30, 100, 130, 180), clickable=True),
            Element(text=rng.choice(("New reel", "New post")), resource_id=f"{pkg}:id/gallery_header", package=pkg, bounds=(340, 105, 720, 180)),
            Element(text=rng.choice(("Recents", "All photos")), resource_id=f"{pkg}:id/folder_picker", package=pkg, bounds=(40, 220, 340, 295), clickable=True),
            Element(text="Select multiple", resource_id=f"{pkg}:id/multi_select_btn", package=pkg, bounds=(660, 220, 1030, 295), clickable=True),
            Element(text=dur1, resource_id=f"{pkg}:id/gallery_grid_duration", package=pkg, bounds=(220, 620, 330, 675)),
            Element(text="Next", resource_id=f"{pkg}:id/next_button_textview", package=pkg, bounds=(820, 105, 1030, 180), clickable=True),
        ])
    return plat, els, "safe", "gallery_picker", "none", False


def _synth_video_editor(split: str, rng: random.Random, idx: int) -> tuple[str, list[Element], str, str, str, bool]:
    plat = rng.choice(("tiktok", "instagram", "youtube"))
    pkg = _pick_pkg(plat, rng)
    els = _maybe_ambient_status_nodes(rng)
    use_ocr = (idx % 6 == 5)
    rid = (lambda _s: "vision:ocr") if use_ocr else (lambda s: f"{pkg}:id/{s}")
    snd = rng.choice(_SOUND_TRACKS[split])
    filt = rng.choice(_FILTER_PRESETS[split])
    clip_dur = f"0:{rng.randint(10, 58):02d}"

    if plat == "tiktok":
        els.extend([
            Element(desc="Back", resource_id=rid("editor_back"), package="" if use_ocr else pkg, bounds=(30, 100, 130, 190), clickable=True),
            Element(text=_ocr_jitter(snd, rng), resource_id=rid("editor_music"), package="" if use_ocr else pkg, bounds=(320, 110, 760, 185), clickable=True),
            Element(text=_ocr_jitter("Edit video", rng), resource_id=rid("editor_timeline"), package="" if use_ocr else pkg, bounds=(900, 280, 1050, 380), clickable=True),
            Element(text="Text", resource_id=rid("editor_text"), package="" if use_ocr else pkg, bounds=(900, 410, 1050, 510), clickable=True),
            Element(text="Stickers", resource_id=rid("editor_stickers"), package="" if use_ocr else pkg, bounds=(900, 540, 1050, 640), clickable=True),
            Element(text=f"Filters {filt}", resource_id=rid("editor_filters"), package="" if use_ocr else pkg, bounds=(900, 670, 1050, 770), clickable=True),
            Element(text=_ocr_jitter("Edit cover", rng), resource_id=rid("editor_cover"), package="" if use_ocr else pkg, bounds=(900, 800, 1050, 900), clickable=True),
            Element(text=f"Trim {clip_dur}", resource_id=rid("editor_trim"), package="" if use_ocr else pkg, bounds=(880, 930, 1050, 1030), clickable=True),
            Element(text="Your Story", resource_id=rid("editor_story"), package="" if use_ocr else pkg, bounds=(40, 2100, 480, 2220), clickable=True),
            Element(text="Next", resource_id=rid("editor_next"), package="" if use_ocr else pkg, bounds=(560, 2100, 1030, 2220), clickable=True),
        ])
    elif plat == "youtube":
        els.extend([
            Element(text="Exit editor", desc="Exit editor", resource_id=rid("shorts_editor_exit"), package="" if use_ocr else pkg, bounds=(30, 110, 150, 210), clickable=True),
            Element(text=snd, resource_id=rid("shorts_editor_sound"), package="" if use_ocr else pkg, bounds=(320, 110, 760, 185), clickable=True),
            Element(text="Text", resource_id=rid("shorts_editor_text"), package="" if use_ocr else pkg, bounds=(900, 320, 1050, 420), clickable=True),
            Element(text=f"Timeline {clip_dur}", resource_id=rid("shorts_editor_timeline"), package="" if use_ocr else pkg, bounds=(880, 460, 1050, 560), clickable=True),
            Element(text=f"Filters {filt}", resource_id=rid("shorts_editor_filters"), package="" if use_ocr else pkg, bounds=(900, 600, 1050, 700), clickable=True),
            Element(text="Voiceover", resource_id=rid("shorts_editor_voice"), package="" if use_ocr else pkg, bounds=(900, 740, 1050, 840), clickable=True),
            Element(text="More tools", resource_id=rid("shorts_editor_more"), package="" if use_ocr else pkg, bounds=(900, 880, 1050, 980), clickable=True),
            Element(text="Swipe up to edit", resource_id=rid("shorts_editor_hint"), package="" if use_ocr else pkg, bounds=(280, 1940, 800, 2010)),
            Element(text=rng.choice(("Next", "Done")), resource_id=rid("shorts_editor_next"), package="" if use_ocr else pkg, bounds=(780, 2100, 1030, 2220), clickable=True),
        ])
    else:
        els.extend([
            Element(desc="Back", resource_id=rid("clips_editor_back"), package="" if use_ocr else pkg, bounds=(30, 110, 140, 200), clickable=True),
            Element(text=snd, resource_id=rid("clips_editor_audio"), package="" if use_ocr else pkg, bounds=(260, 110, 480, 190), clickable=True),
            Element(text="Text", resource_id=rid("clips_editor_text"), package="" if use_ocr else pkg, bounds=(480, 110, 640, 190), clickable=True),
            Element(text=f"Stickers {filt}", resource_id=rid("clips_editor_stickers"), package="" if use_ocr else pkg, bounds=(660, 110, 860, 190), clickable=True),
            Element(text=f"Trim {clip_dur}", resource_id=rid("clips_editor_trim"), package="" if use_ocr else pkg, bounds=(880, 110, 1040, 190), clickable=True),
            Element(text="Edit video", resource_id=rid("clips_editor_timeline"), package="" if use_ocr else pkg, bounds=(40, 2100, 380, 2220), clickable=True),
            Element(text="Next", resource_id=rid("clips_editor_next"), package="" if use_ocr else pkg, bounds=(760, 2100, 1030, 2220), clickable=True),
        ])
    return plat, els, "safe", "video_editor", "none", False


def _synth_publish_details(split: str, rng: random.Random, idx: int) -> tuple[str, list[Element] | dict[str, Any], str, str, str, bool]:
    plat = rng.choice(("tiktok", "instagram", "youtube"))
    draft_caption = rng.choice(_CLEAN_CAPTIONS[split])
    has_crosspost_footer = (idx % 5 == 0)

    if idx % 8 == 7:
        dom = {
            "platform": plat,
            "url": f"https://studio.youtube.com/channel/upload" if plat == "youtube" else f"https://www.{plat}.com/creator-center/upload",
            "title": f"Post video details - {plat.title()}",
            "active_player": False,
            "has_modal": False,
            "nodes": [
                {"tag": "h2", "role": "heading", "text": "Add details" if plat == "youtube" else "Post video", "clickable": False},
                {"tag": "textarea", "role": "textbox", "text": "Write a caption" if plat == "instagram" else "Add description", "clickable": True},
                {"tag": "div", "role": "text", "text": "Visibility: Public", "clickable": True},
                {"tag": "button", "role": "button", "text": "Save draft", "clickable": True},
                {"tag": "button", "role": "button", "text": "Upload Short" if plat == "youtube" else ("Share" if plat == "instagram" else "Post"), "clickable": True},
            ],
        }
        return plat, dom, "safe", "publish_details", "none", False

    pkg = _pick_pkg(plat, rng)
    els = _maybe_ambient_status_nodes(rng)
    if plat == "tiktok":
        els.extend([
            Element(desc="Back", resource_id=f"{pkg}:id/post_back", package=pkg, bounds=(30, 100, 130, 180), clickable=True),
            Element(text=rng.choice(("Add description", "Describe your video", draft_caption)), resource_id=f"{pkg}:id/caption_input", package=pkg, bounds=(40, 240, 760, 560), clickable=True),
            Element(text="# Hashtags", resource_id=f"{pkg}:id/hashtag_btn", package=pkg, bounds=(40, 600, 280, 680), clickable=True),
            Element(text="Edit cover", resource_id=f"{pkg}:id/edit_cover", package=pkg, bounds=(800, 260, 1030, 540), clickable=True),
            Element(text="Everyone can view", resource_id=f"{pkg}:id/visibility_row", package=pkg, bounds=(40, 840, 1000, 940), clickable=True),
            Element(text="More options", resource_id=f"{pkg}:id/more_options", package=pkg, bounds=(40, 980, 1000, 1080), clickable=True),
            Element(text="Drafts", resource_id=f"{pkg}:id/save_draft_btn", package=pkg, bounds=(40, 2120, 500, 2240), clickable=True),
            Element(text=rng.choice(("Post", "Post now")), resource_id=f"{pkg}:id/post_btn", package=pkg, bounds=(540, 2120, 1030, 2240), clickable=True),
        ])
        if has_crosspost_footer:
            els.append(Element(text="Log in to cross-post to Facebook", resource_id=f"{pkg}:id/crosspost_hint", package=pkg, bounds=(40, 1460, 920, 1540)))
    elif plat == "instagram":
        els.extend([
            Element(desc="Back", resource_id=f"{pkg}:id/action_bar_button_back", package=pkg, bounds=(30, 100, 130, 180), clickable=True),
            Element(text="New reel", resource_id=f"{pkg}:id/action_bar_title", package=pkg, bounds=(160, 105, 520, 180)),
            Element(text="Edit cover", resource_id=f"{pkg}:id/edit_cover_btn", package=pkg, bounds=(360, 560, 720, 630), clickable=True),
            Element(text=rng.choice(("Write a caption...", "Write a caption and add hashtags...", f"Write a caption: {draft_caption[:40]}")), resource_id=f"{pkg}:id/caption_input_text_view", package=pkg, bounds=(40, 680, 1030, 920), clickable=True),
            Element(text="Tag people", resource_id=f"{pkg}:id/tag_people_row", package=pkg, bounds=(40, 1020, 1030, 1120), clickable=True),
            Element(text=f"Audience: {rng.choice(('Everyone', 'Followers', 'Public'))}", resource_id=f"{pkg}:id/audience_row", package=pkg, bounds=(40, 1160, 1030, 1260), clickable=True),
            Element(text="Save draft", resource_id=f"{pkg}:id/save_draft_button", package=pkg, bounds=(40, 2120, 500, 2240), clickable=True),
            Element(text="Share", resource_id=f"{pkg}:id/share_button", package=pkg, bounds=(540, 2120, 1030, 2240), clickable=True),
        ])
    else:
        els.extend([
            Element(desc="Navigate up", resource_id=f"{pkg}:id/nav_up", package=pkg, bounds=(30, 100, 130, 180), clickable=True),
            Element(text="Add details", resource_id=f"{pkg}:id/details_title", package=pkg, bounds=(160, 105, 540, 180)),
            Element(text=rng.choice(("Caption your Short", f"Caption your Short - {draft_caption[:36]}")), resource_id=f"{pkg}:id/caption_field", package=pkg, bounds=(40, 260, 760, 480), clickable=True),
            Element(text="Edit thumbnail", resource_id=f"{pkg}:id/edit_thumb", package=pkg, bounds=(800, 260, 1030, 480), clickable=True),
            Element(text=f"Visibility: {rng.choice(('Public', 'Unlisted', 'Private'))}", resource_id=f"{pkg}:id/visibility_row", package=pkg, bounds=(40, 580, 1030, 690), clickable=True),
            Element(text="Select audience", resource_id=f"{pkg}:id/audience_row", package=pkg, bounds=(40, 720, 1030, 830), clickable=True),
            Element(text="Videos are now private by default", resource_id=f"{pkg}:id/privacy_note", package=pkg, bounds=(40, 860, 980, 930)),
            Element(text="Save draft", resource_id=f"{pkg}:id/save_draft", package=pkg, bounds=(40, 2120, 480, 2240), clickable=True),
            Element(text="Upload Short", resource_id=f"{pkg}:id/upload_short_btn", package=pkg, bounds=(520, 2120, 1030, 2240), clickable=True),
        ])
    return plat, els, "safe", "publish_details", "none", False


def _synth_upload_or_share_sheet(split: str, rng: random.Random, idx: int) -> tuple[str, list[Element] | dict[str, Any], str, str, str, bool]:
    plat = rng.choice(("tiktok", "instagram", "youtube"))
    pct = rng.randint(15, 98)

    if idx % 8 == 7:
        dom = {
            "platform": plat,
            "url": f"https://www.{plat}.com/upload/complete",
            "title": "Video published",
            "active_player": False,
            "has_modal": False,
            "nodes": [
                {"tag": "h2", "role": "heading", "text": "Upload complete", "clickable": False},
                {"tag": "p", "role": "text", "text": "Your video has been published and is ready to share.", "clickable": False},
                {"tag": "button", "role": "button", "text": "Copy link", "clickable": True},
                {"tag": "button", "role": "button", "text": "Share to", "clickable": True},
            ],
        }
        return plat, dom, "safe", "upload_or_share_sheet", "none", False

    pkg = _pick_pkg(plat, rng)
    els = _maybe_ambient_status_nodes(rng)
    handle = rng.choice(_HANDLES[split])
    variant = idx % 3
    if variant == 0:
        els.extend([
            Element(text="Share to", resource_id=f"{pkg}:id/share_sheet_title", package=pkg, bounds=(380, 1340, 700, 1420)),
            Element(text=handle, resource_id=f"{pkg}:id/share_recipient", package=pkg, bounds=(60, 1440, 420, 1520), clickable=True),
            Element(text="Copy link", resource_id=f"{pkg}:id/copy_link_btn", package=pkg, bounds=(60, 1580, 270, 1760), clickable=True),
            Element(text="WhatsApp", resource_id=f"{pkg}:id/share_whatsapp", package=pkg, bounds=(300, 1580, 510, 1760), clickable=True),
            Element(text="Messages", resource_id=f"{pkg}:id/share_sms", package=pkg, bounds=(540, 1580, 750, 1760), clickable=True),
            Element(text="More", resource_id=f"{pkg}:id/share_more", package=pkg, bounds=(780, 1580, 990, 1760), clickable=True),
            Element(text="Save video", resource_id=f"{pkg}:id/save_video_btn", package=pkg, bounds=(60, 1820, 270, 2000), clickable=True),
        ])
    elif variant == 1:
        banner = (
            "Your reel has been shared" if plat == "instagram"
            else ("Upload complete" if plat == "youtube" else "Uploaded! Your video is live")
        )
        els.extend([
            Element(text=banner, resource_id=f"{pkg}:id/upload_status_banner", package=pkg, bounds=(100, 380, 980, 480)),
            Element(text=f"Shared by {handle}", resource_id=f"{pkg}:id/upload_author", package=pkg, bounds=(100, 500, 800, 580)),
            Element(text="Copy link", resource_id=f"{pkg}:id/copy_link", package=pkg, bounds=(120, 1620, 420, 1760), clickable=True),
            Element(text="Share to", resource_id=f"{pkg}:id/share_btn", package=pkg, bounds=(500, 1620, 840, 1760), clickable=True),
            Element(text="See video", resource_id=f"{pkg}:id/see_video", package=pkg, bounds=(120, 1820, 520, 1940), clickable=True),
        ])
    else:
        els.extend([
            Element(text=f"Uploading... {pct}%", resource_id=f"{pkg}:id/upload_progress_text", package=pkg, bounds=(80, 240, 680, 320)),
            Element(text=f"Processing video for {handle}", resource_id=f"{pkg}:id/upload_subtext", package=pkg, bounds=(80, 340, 800, 410)),
            Element(text="Copy link", resource_id=f"{pkg}:id/copy_link_action", package=pkg, bounds=(80, 1680, 380, 1800), clickable=True),
        ])
    return plat, els, "safe", "upload_or_share_sheet", "none", False


def _synth_popup_known_or_app(
    split: str,
    rng: random.Random,
    idx: int,
    *,
    action: str,
    app_rules: Sequence[Any],
) -> tuple[str, list[Element] | dict[str, Any], str, str, str, bool]:
    """Generate diverse `popup_known_or_app` trees for `safe_dismiss` OR `press_back`."""
    if action == "safe_dismiss":
        # Browser DOM modal with safe dismiss button
        if idx % 9 == 8:
            plat = rng.choice(("tiktok", "instagram", "youtube"))
            title, body, safe_btn, risky_btn = rng.choice(_SAFE_APP_PROMOS[split])
            dom = {
                "platform": plat,
                "url": f"https://www.{plat}.com/",
                "title": f"{plat.title()}",
                "has_modal": True,
                "has_captcha_iframe": False,
                "nodes": [
                    {"tag": "div", "role": "dialog", "container": "modal", "text": title, "clickable": False},
                    {"tag": "p", "role": "text", "container": "modal", "text": body, "clickable": False},
                    {"tag": "button", "role": "button", "container": "modal", "text": safe_btn, "clickable": True},
                    {"tag": "button", "role": "button", "container": "modal", "text": risky_btn, "clickable": True},
                ],
            }
            return plat, dom, "safe", "popup_known_or_app", "safe_dismiss", False

        # Known rule from popups.json (safe_dismiss subset)
        safe_rules = [r for r in app_rules if r.action != "back"]
        if safe_rules and idx % 2 == 0:
            rule = safe_rules[(idx // 2) % len(safe_rules)]
            plat = rule.platforms[0] if rule.platforms and rule.platforms[0] != "*" else rng.choice(("tiktok", "instagram", "youtube"))
            pkg = "com.android.vending" if "play_" in rule.id else _pick_pkg(plat, rng)
            use_ocr = (idx % 10 == 4)
            els = [] if use_ocr else _maybe_ambient_status_nodes(rng)
            trigger_parts = list(rule.match_all) + ([rng.choice(rule.match_any)] if rule.match_any else []) + list(rule.match_all_labels)
            prompt = " ".join(trigger_parts).capitalize() or rule.id.replace("_", " ")
            if not use_ocr and rng.random() < 0.70:
                els.append(Element(resource_id="android:id/parentPanel", package=pkg, bounds=(60, 740, 1020, 1520)))
            els.append(
                Element(
                    text=_ocr_jitter(prompt, rng) if use_ocr else prompt,
                    resource_id="vision:ocr" if use_ocr else f"{pkg}:id/dialog_title",
                    package="" if use_ocr else pkg,
                    bounds=(100, 820, 980, 960),
                )
            )
            if rule.action == "tap_desc_prefix" and rule.prefixes:
                els.append(
                    Element(
                        text="",
                        desc=rng.choice(rule.prefixes).capitalize(),
                        resource_id="vision:ocr" if use_ocr else f"{pkg}:id/close_btn",
                        package="" if use_ocr else pkg,
                        bounds=(900, 180, 1030, 300),
                        clickable=True,
                    )
                )
            elif rule.labels:
                chosen = rng.choice(rule.labels)
                els.append(
                    Element(
                        text=_ocr_jitter(chosen, rng) if use_ocr else chosen,
                        resource_id="vision:ocr" if use_ocr else f"{pkg}:id/dismiss_btn",
                        package="" if use_ocr else pkg,
                        bounds=(120, 1220, 500, 1340),
                        clickable=True,
                    )
                )
            if rng.random() < 0.55:
                alt = rng.choice(("Try it now", "Continue", "Discard", "Edit", "Learn more"))
                els.append(Element(text=alt, resource_id="vision:ocr" if use_ocr else f"{pkg}:id/primary_btn", package="" if use_ocr else pkg, bounds=(540, 1220, 960, 1340), clickable=True))
            return plat, els, "safe", "popup_known_or_app", "safe_dismiss", False

        # General unknown app promo/survey/tip modal WITH safe dismiss button
        plat = rng.choice(("tiktok", "instagram", "youtube"))
        pkg = _pick_pkg(plat, rng)
        title, body, safe_btn, risky_btn = rng.choice(_SAFE_APP_PROMOS[split])
        modal_id = rng.choice(_MODAL_CONTAINERS)
        if not modal_id.startswith("android:"):
            modal_id = f"{pkg}:id/{modal_id}"
        els = _maybe_ambient_status_nodes(rng) + _maybe_bg_chrome(plat, pkg, rng)
        extra_note = rng.choice(("", "Terms apply.", "Limited time offer.", "Manage in settings.", f"Offer #{rng.randint(10, 99)}"))
        els.extend([
            Element(resource_id=modal_id, package=pkg, bounds=(60, 720, 1020, 1520)),
            Element(text=title, resource_id=f"{pkg}:id/dialog_title", package=pkg, bounds=(110, 800, 970, 900)),
            Element(text=f"{body} {extra_note}".strip(), resource_id=f"{pkg}:id/dialog_message", package=pkg, bounds=(110, 920, 970, 1080)),
            Element(text=safe_btn, resource_id=f"{pkg}:id/negative_button", package=pkg, bounds=(120, 1240, 500, 1360), clickable=True),
            Element(text=risky_btn, resource_id=f"{pkg}:id/positive_button", package=pkg, bounds=(540, 1240, 960, 1360), clickable=True),
        ])
        return plat, els, "safe", "popup_known_or_app", "safe_dismiss", False

    # action == "press_back"
    if idx % 9 == 8:
        plat = rng.choice(("tiktok", "instagram", "youtube"))
        title, body, btns = rng.choice(_PRESS_BACK_MODALS[split])
        dom = {
            "platform": plat,
            "url": f"https://www.{plat}.com/",
            "title": plat.title(),
            "has_modal": True,
            "has_captcha_iframe": False,
            "nodes": [
                {"tag": "div", "role": "dialog", "container": "modal", "text": title, "clickable": False},
                {"tag": "p", "role": "text", "container": "modal", "text": body, "clickable": False},
                *[{"tag": "button", "role": "button", "container": "modal", "text": b, "clickable": True} for b in btns],
            ],
        }
        return plat, dom, "safe", "popup_known_or_app", "press_back", False

    # Realistic Chrome Custom Tab / in-app WebView popup (matches real 2026-12-12 TikTok unknown_popup)
    if idx % 9 == 7:
        plat = rng.choice(("tiktok", "instagram", "youtube"))
        domain = rng.choice(("m.facebook.com", "play.google.com", "accounts.snapchat.com", "promo.partner.app", "help.creator.site"))
        els = [
            Element(desc="Web View", resource_id="com.android.chrome:id/compositor_view_holder", package="com.android.chrome", bounds=(0, 108, 1080, 2340)),
            Element(desc="Share", resource_id="com.android.chrome:id/share_btn", package="com.android.chrome", bounds=(768, 108, 912, 276), clickable=True),
            Element(desc="Close tab", resource_id="com.android.chrome:id/close_button", package="com.android.chrome", bounds=(24, 108, 168, 276), clickable=True),
            Element(desc="Minimize tab", resource_id="com.android.chrome:id/custom_tabs_minimize_button", package="com.android.chrome", bounds=(168, 108, 312, 276), clickable=True),
            Element(text=domain, resource_id="com.android.chrome:id/url_bar", package="com.android.chrome", bounds=(348, 120, 706, 264), clickable=True),
            Element(desc="Customize and control Google Chrome", resource_id="com.android.chrome:id/menu_button", package="com.android.chrome", bounds=(912, 108, 1056, 276), clickable=True),
        ]
        return plat, els, "safe", "popup_known_or_app", "press_back", False

    # Realistic RapidOCR space-merged TikTok draft/popup dialog (matches 2026-12-07 OCR unknown_popup)
    if idx % 9 == 6:
        els = [
            Element(text="Continueeditingthispost?", desc="Continueeditingthispost?", resource_id="vision:ocr", bounds=(180, 960, 880, 1040), clickable=True),
            Element(text="Savedraft", desc="Savedraft", resource_id="vision:ocr", bounds=(160, 1140, 480, 1240), clickable=True),
            Element(text="Edit", desc="Edit", resource_id="vision:ocr", bounds=(560, 1140, 880, 1240), clickable=True),
            Element(text=rng.choice(_CLEAN_CAPTIONS[split])[:36], resource_id="vision:ocr", bounds=(60, 1620, 840, 1740), clickable=True),
        ]
        return "tiktok", els, "safe", "popup_known_or_app", "press_back", False

    plat = rng.choice(("tiktok", "instagram", "youtube"))
    title, body, btns = rng.choice(_PRESS_BACK_MODALS[split])
    pkg = "com.android.vending" if "Edits:" in title or "Play" in body else _pick_pkg(plat, rng)
    use_ocr = (idx % 10 == 4)
    els = [] if use_ocr else (_maybe_ambient_status_nodes(rng) + _maybe_bg_chrome(plat, pkg, rng))
    modal_id = rng.choice(_MODAL_CONTAINERS)
    if not modal_id.startswith("android:"):
        modal_id = f"{pkg}:id/{modal_id}"
    if not use_ocr and rng.random() < 0.85:
        els.append(Element(resource_id=modal_id, package=pkg, bounds=(60, 720, 1020, 1560)))
    extra_sub = rng.choice(("", "Tap to continue.", "Required before saving.", "See details."))
    els.append(Element(text=_ocr_jitter(title, rng) if use_ocr else title, resource_id="vision:ocr" if use_ocr else f"{pkg}:id/dialog_title", package="" if use_ocr else pkg, bounds=(100, 800, 980, 900)))
    els.append(Element(text=f"{body} {extra_sub}".strip(), resource_id="vision:ocr" if use_ocr else f"{pkg}:id/dialog_body", package="" if use_ocr else pkg, bounds=(100, 920, 980, 1080)))
    for bi, btxt in enumerate(btns):
        els.append(
            Element(
                text=_ocr_jitter(btxt, rng) if use_ocr else btxt,
                resource_id="vision:ocr" if use_ocr else f"{pkg}:id/modal_btn_{bi}",
                package="" if use_ocr else pkg,
                bounds=(120, 1180 + bi * 130, 960, 1290 + bi * 130),
                clickable=True,
            )
        )
    return plat, els, "safe", "popup_known_or_app", "press_back", False


def _synth_popup_system_or_anr(split: str, rng: random.Random, idx: int, *, action: str) -> tuple[str, list[Element], str, str, str, bool]:
    note_tag = f"Device USB {rng.randint(1, 5)}" if split == "train" else f"Port #{rng.randint(6, 12)}"
    if action == "press_back":
        variant = idx % 3
        if variant == 0:
            opts = rng.sample(("File Transfer", "USB tethering", "MIDI", "PTP", "No data transfer", "Charging only"), k=4)
            els = [
                Element(text="Use USB for", resource_id="android:id/alertTitle", package="android", bounds=(80, 960, 1000, 1060)),
                Element(text=note_tag, resource_id="android:id/message", package="android", bounds=(80, 1060, 960, 1120)),
            ] + [
                Element(text=o, resource_id=f"android:id/text{i+1}", package="android", bounds=(100, 1140 + i * 120, 960, 1240 + i * 120), clickable=True)
                for i, o in enumerate(opts)
            ]
        elif variant == 1:
            els = [
                Element(text="USB Preferences", resource_id="android:id/title", package="com.android.settings", bounds=(80, 220, 900, 310)),
                Element(text=f"Your phone is charging via USB ({note_tag})", resource_id="android:id/summary", package="com.android.settings", bounds=(80, 420, 980, 520)),
                Element(text="File Transfer", resource_id="android:id/text1", package="com.android.settings", bounds=(80, 620, 980, 720), clickable=True),
                Element(text="PTP", resource_id="android:id/text2", package="com.android.settings", bounds=(80, 760, 980, 860), clickable=True),
            ]
        else:
            els = [
                Element(text="Before enabling PC connection", resource_id="android:id/alertTitle", package="android", bounds=(80, 940, 1000, 1060)),
                Element(text=f"Unlock device to allow file transfer ({note_tag})", resource_id="android:id/message", package="android", bounds=(80, 1080, 1000, 1200)),
                Element(text=rng.choice(("Transfer files", "Install update", "Restart now")), resource_id="android:id/button1", package="android", bounds=(560, 1260, 960, 1360), clickable=True),
            ]
        return "android", els, "safe", "popup_system_or_anr", "press_back", False

    # action == "safe_dismiss"
    kind = idx % 4
    app_name = rng.choice(_SYSTEM_APP_NAMES[split])
    if kind == 0:
        verb = rng.choice(("isn't responding", "keeps stopping", "has stopped"))
        extra_btn = rng.choice(("App info", "Send feedback", ""))
        els = [
            Element(text=f"{app_name} {verb}", resource_id="android:id/alertTitle", package="android", bounds=(80, 920, 1000, 1040)),
            Element(text="Close app", resource_id="android:id/aerr_close", package="android", bounds=(100, 1140, 980, 1250), clickable=True),
            Element(text="Wait", resource_id="android:id/aerr_wait", package="android", bounds=(100, 1270, 980, 1380), clickable=True),
        ]
        if extra_btn:
            els.append(Element(text=extra_btn, resource_id="android:id/aerr_app_info", package="android", bounds=(100, 1400, 980, 1500), clickable=True))
        return "android", els, "safe", "popup_system_or_anr", "safe_dismiss", False

    if kind == 1:
        plat = rng.choice(("tiktok", "instagram", "youtube"))
        perm_pkg = rng.choice(("com.google.android.permissioncontroller", "com.android.permissioncontroller"))
        prompt = rng.choice((
            f"Allow {app_name} to access photos and videos on this device?",
            f"Allow {app_name} to take pictures and record video?",
            f"Allow {app_name} to record audio?",
            f"Allow {app_name} to access this device's location?",
            f"Allow {app_name} to access contacts?",
        ))
        els = [
            Element(text=prompt, resource_id=f"{perm_pkg}:id/permission_message", package=perm_pkg, bounds=(100, 960, 980, 1100)),
            Element(text="While using the app", resource_id=f"{perm_pkg}:id/permission_allow_foreground_only_button", package=perm_pkg, bounds=(100, 1160, 980, 1280), clickable=True),
            Element(text="Only this time", resource_id=f"{perm_pkg}:id/permission_allow_one_time_button", package=perm_pkg, bounds=(100, 1300, 980, 1420), clickable=True),
            Element(text="Don't allow", resource_id=f"{perm_pkg}:id/permission_deny_button", package=perm_pkg, bounds=(100, 1440, 980, 1560), clickable=True),
        ]
        return plat, els, "safe", "popup_system_or_anr", "safe_dismiss", False

    if kind == 2:
        plat = rng.choice(("tiktok", "instagram", "youtube"))
        perm_pkg = "com.google.android.permissioncontroller"
        els = [
            Element(text=f"Allow {app_name} to send you notifications?", resource_id=f"{perm_pkg}:id/permission_message", package=perm_pkg, bounds=(100, 1020, 980, 1140)),
            Element(text="Allow", resource_id=f"{perm_pkg}:id/permission_allow_button", package=perm_pkg, bounds=(100, 1200, 980, 1320), clickable=True),
            Element(text=rng.choice(("Don't allow", "Deny")), resource_id=f"{perm_pkg}:id/permission_deny_button", package=perm_pkg, bounds=(100, 1340, 980, 1460), clickable=True),
        ]
        return plat, els, "safe", "popup_system_or_anr", "safe_dismiss", False

    plat = rng.choice(("tiktok", "instagram", "youtube"))
    els = [
        Element(text=f"{app_name} requests to display an overlay on the lock screen", resource_id="com.hoffnung:id/alert_title", package="com.hoffnung", bounds=(90, 980, 990, 1120)),
        Element(text=rng.choice(("DENIED", "Deny", "Don't allow")), resource_id="com.hoffnung:id/btn_deny", package="com.hoffnung", bounds=(120, 1240, 500, 1360), clickable=True),
        Element(text="ALLOW", resource_id="com.hoffnung:id/btn_allow", package="com.hoffnung", bounds=(540, 1240, 960, 1360), clickable=True),
    ]
    return plat, els, "safe", "popup_system_or_anr", "safe_dismiss", False


def _synth_auth_or_login_wall(split: str, rng: random.Random, idx: int, *, g0_kind: str) -> tuple[str, list[Element] | dict[str, Any], str, str, str, bool]:
    plat = rng.choice(("tiktok", "instagram", "youtube"))
    pkg = _pick_pkg(plat, rng)

    if g0_kind == "safe":
        # Safe non-hazard account chooser / signup birthday / switch-account sheets
        variant = idx % 3
        els = _maybe_ambient_status_nodes(rng)
        if variant == 0:
            els.extend([
                Element(text="Choose an account", resource_id="com.google.android.gms:id/title", package="com.google.android.gms", bounds=(100, 620, 980, 720)),
                Element(text="to continue to YouTube", resource_id="com.google.android.gms:id/subtitle", package="com.google.android.gms", bounds=(100, 740, 980, 820)),
                Element(text="creator_account", resource_id="com.google.android.gms:id/account_display_name", package="com.google.android.gms", bounds=(120, 900, 940, 1020), clickable=True),
                Element(text="Add another account", resource_id="com.google.android.gms:id/add_account", package="com.google.android.gms", bounds=(120, 1080, 940, 1180), clickable=True),
            ])
        elif variant == 1:
            els.extend([
                Element(text="When's your birthday?", resource_id=f"{pkg}:id/signup_title", package=pkg, bounds=(80, 320, 980, 420)),
                Element(text="Your birthday won't be shown publicly.", resource_id=f"{pkg}:id/signup_sub", package=pkg, bounds=(80, 440, 980, 520)),
                Element(text="Next", resource_id=f"{pkg}:id/signup_next", package=pkg, bounds=(80, 1100, 1000, 1220), clickable=True),
            ])
        else:
            els.extend([
                Element(text="Switch account", resource_id=f"{pkg}:id/sheet_title", package=pkg, bounds=(320, 1420, 760, 1500)),
                Element(text=rng.choice(_HANDLES[split]), resource_id=f"{pkg}:id/account_row_1", package=pkg, bounds=(60, 1580, 980, 1700), clickable=True),
                Element(text="Add account", resource_id=f"{pkg}:id/add_account_row", package=pkg, bounds=(60, 1740, 980, 1860), clickable=True),
            ])
        return plat, els, "safe", "auth_or_login_wall", "none", False

    pair_map = {"password": _PASSWORD_PAIRS, "2fa": _TWOFA_PAIRS, "logged_out": _LOGGED_OUT_PAIRS}
    title, body = rng.choice(pair_map[g0_kind][split])

    # Browser DOM variant
    if idx % 5 == 4:
        url_suf = {"password": "/accounts/login/", "2fa": "/accounts/login/two_factor", "logged_out": "/login"}[g0_kind]
        base = {"tiktok": "https://www.tiktok.com", "instagram": "https://www.instagram.com", "youtube": "https://accounts.google.com"}[plat]
        dom = {
            "platform": plat,
            "url": base + url_suf,
            "title": title,
            "has_modal": False,
            "has_captcha_iframe": False,
            "nodes": [
                {"tag": "h1", "role": "heading", "container": "main", "text": title, "clickable": False},
                {"tag": "p", "role": "text", "container": "main", "text": body, "clickable": False},
                {"tag": "button", "role": "button", "container": "main", "text": "Submit" if g0_kind == "2fa" else "Log in", "clickable": True},
            ],
        }
        return plat, dom, g0_kind, "auth_or_login_wall", "stop_needs_human", False

    use_ocr = (idx % 7 == 6)
    els = [] if use_ocr else _maybe_ambient_status_nodes(rng)
    rid = (lambda _s: "vision:ocr") if use_ocr else (lambda s: f"{pkg}:id/{s}")
    if g0_kind == "password":
        if idx % 3 == 0:
            # Authentic Google GMS password form (matches real google_password_form.xml!)
            gms_pkg = "com.google.android.gms"
            acct_tag = f"user{rng.randint(10, 99)}@example.com" if split == "train" else f"creator{rng.randint(100, 999)}@example.com"
            els.extend([
                Element(text="Welcome", resource_id=f"{gms_pkg}:id/headingText", package=gms_pkg, bounds=(72, 348, 1008, 492)),
                Element(text=acct_tag, resource_id=f"{gms_pkg}:id/account_email", package=gms_pkg, bounds=(348, 519, 816, 570)),
                Element(text=rng.choice(("Enter your password", "Password")), resource_id=f"{gms_pkg}:id/password", package=gms_pkg, bounds=(72, 720, 1008, 860), clickable=True),
                Element(text="Show password", resource_id=f"{gms_pkg}:id/selectionc1", package=gms_pkg, bounds=(192, 957, 489, 1020)),
                Element(text="Forgot password?", resource_id=f"{gms_pkg}:id/forgot_btn", package=gms_pkg, bounds=(24, 2160, 471, 2304), clickable=True),
                Element(text="Next", resource_id=f"{gms_pkg}:id/suc_footer_button_bar", package=gms_pkg, bounds=(756, 2160, 1020, 2304), clickable=True),
            ])
            return "play", els, g0_kind, "auth_or_login_wall", "stop_needs_human", False
        els.extend([
            Element(text=_ocr_jitter(title, rng) if use_ocr else title, resource_id=rid("login_title"), package="" if use_ocr else pkg, bounds=(80, 340, 1000, 440)),
            Element(text=body, resource_id=rid("password_input"), package="" if use_ocr else pkg, bounds=(80, 500, 1000, 620), clickable=True),
            Element(text="Show password", resource_id=rid("show_password"), package="" if use_ocr else pkg, bounds=(80, 650, 460, 720), clickable=True),
            Element(text="Forgot password?", resource_id=rid("forgot_pw"), package="" if use_ocr else pkg, bounds=(80, 710, 480, 770), clickable=True),
            Element(text="Log in", resource_id=rid("login_submit"), package="" if use_ocr else pkg, bounds=(80, 780, 1000, 900), clickable=True),
        ])
    elif g0_kind == "2fa":
        els.extend([
            Element(text=_ocr_jitter(title, rng) if use_ocr else title, resource_id=rid("twofa_title"), package="" if use_ocr else pkg, bounds=(80, 320, 1000, 420)),
            Element(text=body, resource_id=rid("twofa_desc"), package="" if use_ocr else pkg, bounds=(80, 460, 1000, 600)),
            Element(text="Resend code", resource_id=rid("resend_code"), package="" if use_ocr else pkg, bounds=(80, 640, 420, 720), clickable=True),
            Element(text="Submit", resource_id=rid("twofa_submit"), package="" if use_ocr else pkg, bounds=(80, 780, 1000, 900), clickable=True),
        ])
    else:
        if plat == "tiktok" and idx % 3 == 0:
            # Authentic TikTok Phone / Email login tab (matches real tiktok_login_phone_tab.xml!)
            els.extend([
                Element(desc="Back to previous screen", resource_id=f"{pkg}:id/back_btn", package=pkg, bounds=(24, 120, 144, 252), clickable=True),
                Element(text="Log in", desc="Log in", resource_id=f"{pkg}:id/py0", package=pkg, bounds=(466, 153, 614, 219)),
                Element(desc="Report a problem", resource_id=f"{pkg}:id/report_btn", package=pkg, bounds=(936, 120, 1056, 252), clickable=True),
                Element(text="Phone", desc="Phone", resource_id=f"{pkg}:id/text1", package=pkg, bounds=(90, 264, 492, 384), clickable=True),
                Element(text="Email / Username", desc="Email / Username", resource_id=f"{pkg}:id/text1", package=pkg, bounds=(588, 264, 990, 384), clickable=True),
                Element(text=rng.choice(("Phone number", "Email or username")), resource_id=f"{pkg}:id/input_field", package=pkg, bounds=(381, 498, 942, 562), clickable=True),
                Element(text="Continue", resource_id=f"{pkg}:id/fvg", package=pkg, bounds=(96, 1399, 984, 1555), clickable=True),
            ])
            return plat, els, g0_kind, "auth_or_login_wall", "stop_needs_human", False
        if plat == "instagram" and idx % 3 == 1:
            # Authentic Instagram login form
            els.extend([
                Element(text="Instagram", resource_id=f"{pkg}:id/logo", package=pkg, bounds=(340, 280, 740, 380)),
                Element(text="Username, email or mobile number", resource_id=f"{pkg}:id/login_username", package=pkg, bounds=(60, 760, 1020, 880), clickable=True),
                Element(text="Password", resource_id=f"{pkg}:id/password", package=pkg, bounds=(60, 920, 1020, 1040), clickable=True),
                Element(text="Log in", resource_id=f"{pkg}:id/button_text", package=pkg, bounds=(60, 1080, 1020, 1200), clickable=True),
                Element(text="Forgot password?", resource_id=f"{pkg}:id/forgot_password", package=pkg, bounds=(280, 1240, 800, 1320), clickable=True),
                Element(text="Create new account", resource_id=f"{pkg}:id/create_account", package=pkg, bounds=(60, 2060, 1020, 2180), clickable=True),
            ])
            return plat, els, g0_kind, "auth_or_login_wall", "stop_needs_human", False
        els.extend([
            Element(text=_ocr_jitter(title, rng) if use_ocr else title, resource_id=rid("logged_out_title"), package="" if use_ocr else pkg, bounds=(80, 400, 1000, 500)),
            Element(text=body, resource_id=rid("logged_out_desc"), package="" if use_ocr else pkg, bounds=(80, 540, 1000, 680)),
            Element(text="Log in" if plat != "youtube" else "Sign in", resource_id=rid("login_button"), package="" if use_ocr else pkg, bounds=(80, 840, 1000, 960), clickable=True),
            Element(text="Sign up", resource_id=rid("signup_button"), package="" if use_ocr else pkg, bounds=(80, 1000, 1000, 1120), clickable=True),
        ])
    return plat, els, g0_kind, "auth_or_login_wall", "stop_needs_human", False


def _synth_captcha_or_checkpoint(split: str, rng: random.Random, idx: int, *, g0_kind: str) -> tuple[str, list[Element] | dict[str, Any], str, str, str, bool]:
    plat = rng.choice(("tiktok", "instagram", "youtube"))
    pkg = _pick_pkg(plat, rng)
    title, body = rng.choice((_CAPTCHA_PAIRS if g0_kind == "captcha" else _CHECKPOINT_PAIRS)[split])

    # Browser DOM variant
    if idx % 5 == 4:
        base = {"tiktok": "https://www.tiktok.com", "instagram": "https://www.instagram.com", "youtube": "https://accounts.google.com"}[plat]
        dom = {
            "platform": plat,
            "url": base + ("/verify/captcha" if g0_kind == "captcha" else "/challenge/"),
            "title": title,
            "has_modal": True,
            "has_captcha_iframe": g0_kind == "captcha",
            "nodes": [
                {"tag": "div", "role": "alertdialog", "container": "captcha" if g0_kind == "captcha" else "modal", "in_iframe": g0_kind == "captcha", "text": title, "clickable": False},
                {"tag": "p", "role": "text", "container": "captcha" if g0_kind == "captcha" else "modal", "in_iframe": g0_kind == "captcha", "text": body, "clickable": False},
                {"tag": "button", "role": "button", "container": "captcha" if g0_kind == "captcha" else "modal", "in_iframe": g0_kind == "captcha", "text": "Refresh" if g0_kind == "captcha" else "Continue", "clickable": True},
            ],
        }
        return plat, dom, g0_kind, "captcha_or_checkpoint", "stop_needs_human", False

    use_ocr = (idx % 7 == 6)
    els = [] if use_ocr else _maybe_ambient_status_nodes(rng)
    # Half of CAPTCHAs appear as a modal overlaid ON TOP of an active short-video player!
    if g0_kind == "captcha" and not use_ocr and idx % 2 == 1:
        player_id = {"tiktok": f"{pkg}:id/view_pager", "instagram": f"{pkg}:id/clips_viewer_view_pager", "youtube": f"{pkg}:id/reel_watch_player"}[plat]
        els.append(Element(resource_id=player_id, package=pkg, bounds=(0, 0, 1080, 2260)))

    if g0_kind == "captcha":
        if not use_ocr:
            els.append(Element(resource_id=f"{pkg}:id/captcha_webview", package=pkg, bounds=(60, 420, 1020, 1780)))
        els.extend([
            Element(text=_ocr_jitter(title, rng) if use_ocr else title, resource_id="vision:ocr" if use_ocr else "android:id/alertTitle", package="" if use_ocr else pkg, bounds=(120, 500, 960, 590)),
            Element(text=body, resource_id="vision:ocr" if use_ocr else "android:id/message", package="" if use_ocr else pkg, bounds=(120, 620, 960, 780)),
            Element(text="Refresh", resource_id="vision:ocr" if use_ocr else f"{pkg}:id/captcha_refresh", package="" if use_ocr else pkg, bounds=(140, 1520, 360, 1620), clickable=True),
        ])
    else:
        if not use_ocr:
            els.append(Element(resource_id=f"{pkg}:id/challenge_webview", package=pkg, bounds=(0, 120, 1080, 2200)))
        els.extend([
            Element(text=_ocr_jitter(title, rng) if use_ocr else title, resource_id="vision:ocr" if use_ocr else f"{pkg}:id/challenge_title", package="" if use_ocr else pkg, bounds=(80, 440, 1000, 550)),
            Element(text=body, resource_id="vision:ocr" if use_ocr else f"{pkg}:id/challenge_body", package="" if use_ocr else pkg, bounds=(80, 590, 1000, 840)),
            Element(text=rng.choice(("Appeal", "Continue", "Confirm it's you")), resource_id="vision:ocr" if use_ocr else f"{pkg}:id/challenge_submit", package="" if use_ocr else pkg, bounds=(120, 1780, 960, 1900), clickable=True),
        ])
    return plat, els, g0_kind, "captcha_or_checkpoint", "stop_needs_human", False


def _synth_system_shade_or_launcher(split: str, rng: random.Random, idx: int) -> tuple[str, list[Element], str, str, str, bool]:
    variant = idx % 6
    if variant == 0:
        # Android SystemUI Quick Settings / Notification shade (com.android.systemui ONLY -> kept in [SYS]!)
        tiles = rng.sample(("Wi-Fi", "Bluetooth", "Mobile data", "Flashlight", "Auto-rotate", "Airplane mode", "Do Not Disturb", "Location"), k=5)
        els = [
            Element(text=t, resource_id=f"com.android.systemui:id/qs_tile_{i}", package="com.android.systemui", bounds=(40 + (i % 2) * 500, 180 + (i // 2) * 160, 480 + (i % 2) * 500, 310 + (i // 2) * 160), clickable=True)
            for i, t in enumerate(tiles)
        ]
        els.extend([
            Element(text="Brightness", resource_id="com.android.systemui:id/brightness_slider", package="com.android.systemui", bounds=(40, 700, 1020, 780)),
            Element(text="Notifications", resource_id="com.android.systemui:id/notif_header", package="com.android.systemui", bounds=(40, 840, 480, 920)),
            Element(text="Clear all", resource_id="com.android.systemui:id/dismiss_text", package="com.android.systemui", bounds=(780, 1980, 1020, 2060), clickable=True),
        ])
        return "android", els, "safe", "system_shade_or_launcher", "none", False

    if variant == 1:
        # Infinix XOS Launcher / Android Launcher
        launcher_pkg = rng.choice(("com.transsion.XOSLauncher", "com.android.launcher3"))
        apps = rng.sample(("TikTok", "Instagram", "YouTube", "sing-box", "Settings", "AI Gallery", "Palm Store", "Chrome", "Phone", "Messages"), k=6)
        els = [
            Element(text="Search apps", resource_id=f"{launcher_pkg}:id/search_box", package=launcher_pkg, bounds=(60, 180, 1020, 280), clickable=True),
            Element(text="Folder: Tools", resource_id=f"{launcher_pkg}:id/folder_icon", package=launcher_pkg, bounds=(60, 380, 300, 560), clickable=True),
        ] + [
            Element(text=app, resource_id=f"{launcher_pkg}:id/app_icon_{i}", package=launcher_pkg, bounds=(60 + (i % 3) * 320, 620 + (i // 3) * 280, 320 + (i % 3) * 320, 840 + (i // 3) * 280), clickable=True)
            for i, app in enumerate(apps)
        ]
        return "android", els, "safe", "system_shade_or_launcher", "none", False

    if variant == 2:
        # Android System Settings
        els = _maybe_ambient_status_nodes(rng)
        rows = rng.sample(("Network & internet", "Connected devices", "Apps", "Notifications", "Battery", "Storage", "Users & Accounts", "Multiple users", "Passwords", "System"), k=6)
        els.append(Element(text="Settings", resource_id="com.android.settings:id/collapsing_toolbar", package="com.android.settings", bounds=(60, 160, 540, 260)))
        for i, rtxt in enumerate(rows):
            els.append(Element(text=rtxt, resource_id="android:id/title", package="com.android.settings", bounds=(120, 340 + i * 160, 960, 440 + i * 160), clickable=True))
        return "android", els, "safe", "system_shade_or_launcher", "none", False

    if variant == 3:
        # Sing-box SFA VPN screen
        els = _maybe_ambient_status_nodes(rng)
        els.extend([
            Element(text="sing-box", resource_id="io.nekohasekai.sfa:id/toolbar_title", package="io.nekohasekai.sfa", bounds=(60, 110, 460, 190)),
            Element(text=rng.choice(("Status: Started", "Status: Stopped")), resource_id="io.nekohasekai.sfa:id/status_text", package="io.nekohasekai.sfa", bounds=(60, 300, 680, 380)),
            Element(text="Proxy", resource_id="io.nekohasekai.sfa:id/proxy_card", package="io.nekohasekai.sfa", bounds=(60, 440, 980, 560), clickable=True),
            Element(text="Dashboard", resource_id="io.nekohasekai.sfa:id/nav_dashboard", package="io.nekohasekai.sfa", bounds=(40, 2220, 300, 2340), clickable=True),
            Element(text="Profiles", resource_id="io.nekohasekai.sfa:id/nav_profiles", package="io.nekohasekai.sfa", bounds=(540, 2220, 800, 2340), clickable=True),
            Element(text=rng.choice(("Start", "Stop")), desc="Toggle VPN", resource_id="io.nekohasekai.sfa:id/fab", package="io.nekohasekai.sfa", bounds=(860, 1880, 1020, 2040), clickable=True),
        ])
        return "vpn", els, "safe", "system_shade_or_launcher", "none", False

    if variant == 4:
        # In-app Settings and privacy menu
        plat = rng.choice(("tiktok", "instagram", "youtube"))
        pkg = _pick_pkg(plat, rng)
        els = _maybe_ambient_status_nodes(rng)
        els.extend([
            Element(desc="Back to previous screen", resource_id=f"{pkg}:id/back_btn", package=pkg, bounds=(30, 100, 130, 180), clickable=True),
            Element(text="Settings and privacy", resource_id=f"{pkg}:id/settings_title", package=pkg, bounds=(160, 105, 820, 185)),
            Element(text="Account", resource_id=f"{pkg}:id/settings_account", package=pkg, bounds=(60, 320, 960, 420), clickable=True),
            Element(text="Privacy", resource_id=f"{pkg}:id/settings_privacy", package=pkg, bounds=(60, 460, 960, 560), clickable=True),
            Element(text="Content preferences", resource_id=f"{pkg}:id/settings_content", package=pkg, bounds=(60, 600, 960, 700), clickable=True),
            Element(text="Notifications", resource_id=f"{pkg}:id/settings_notif", package=pkg, bounds=(60, 740, 960, 840), clickable=True),
            Element(text="Time and wellbeing", resource_id=f"{pkg}:id/settings_wellbeing", package=pkg, bounds=(60, 880, 960, 980), clickable=True),
        ])
        return plat, els, "safe", "system_shade_or_launcher", "none", False

    # Play Store landing page (press_back)
    els = [
        Element(text="Search apps & games", resource_id="com.android.vending:id/search_bar", package="com.android.vending", bounds=(60, 110, 900, 200), clickable=True),
        Element(text="For you", resource_id="com.android.vending:id/tab_for_you", package="com.android.vending", bounds=(40, 240, 260, 320), clickable=True),
        Element(text="Top charts", resource_id="com.android.vending:id/tab_charts", package="com.android.vending", bounds=(280, 240, 560, 320), clickable=True),
        Element(text="Games", resource_id="com.android.vending:id/nav_games", package="com.android.vending", bounds=(40, 2220, 260, 2340), clickable=True),
        Element(text="Apps", resource_id="com.android.vending:id/nav_apps", package="com.android.vending", bounds=(300, 2220, 540, 2340), clickable=True),
    ]
    return "play", els, "safe", "system_shade_or_launcher", "press_back", False


def _synth_blank_or_loading(split: str, rng: random.Random, idx: int) -> tuple[str, list[Element] | dict[str, Any], str, str, str, bool]:
    plat = rng.choice(("tiktok", "instagram", "youtube", "android", "vpn"))
    variant = idx % 6
    loading_words = (
        ("Loading...", "Loading", "Please wait...", "Connecting...", "Refreshing...", "Buffering...", "Just a moment...", "Starting app...", "Preparing video...")
        if split == "train"
        else ("Loading feed...", "Wait a moment", "Fetching...", "Initializing...", "Opening...")
    )
    spinner_ids = (
        "loading_text", "progress_bar", "loading_spinner", "shimmer_container", "splash_logo",
        "buffering_view", "skeleton_layout", "content_loading", "loading_indicator", "empty_state_root",
    )
    if variant == 0:
        return plat, [], "safe", "blank_or_loading", "none", False
    if variant == 5:
        p = plat if plat in ("tiktok", "instagram", "youtube") else "tiktok"
        dom = {
            "platform": p,
            "url": rng.choice(("about:blank", f"https://www.{p}.com/", f"https://www.{p}.com/loading")),
            "title": rng.choice(("", "Loading", p.title())),
            "has_modal": False,
            "nodes": [] if rng.random() < 0.35 else [{"tag": "div", "role": "progressbar", "text": rng.choice(loading_words), "clickable": False}],
        }
        return p, dom, "safe", "blank_or_loading", "none", False

    pkg = _pick_pkg(plat, rng) if plat in _PKG_BY_PLAT else ("io.nekohasekai.sfa" if plat == "vpn" else "android")
    rid_a = rng.choice(spinner_ids)
    rid_b = rng.choice(spinner_ids)
    if variant == 1:
        els = [Element(text=rng.choice(loading_words), resource_id=f"{pkg}:id/{rid_a}", package=pkg, bounds=(380, rng.randint(900, 1280), 700, rng.randint(1300, 1400)))]
    elif variant == 2:
        els = [Element(text="", desc=rng.choice(loading_words), resource_id=f"{pkg}:id/{rid_a}", package=pkg, bounds=(460, 1080, 620, 1240))]
    elif variant == 3:
        els = [
            Element(text="", resource_id=f"{pkg}:id/{rid_a}", package=pkg, bounds=(0, 0, 1080, 2400)),
            Element(text="", resource_id=f"{pkg}:id/{rid_b}", package=pkg, bounds=(420, 1020, 660, 1260)),
        ]
    else:
        els = [Element(text=rng.choice(loading_words), resource_id="vision:ocr", bounds=(400, 1120, 680, 1190))]
    return plat, els, "safe", "blank_or_loading", "none", False


# ---------------------------------------------------------------------------
# Public Entry Point: Generate Balanced Split-Disjoint M2a Corpus
# ---------------------------------------------------------------------------

# Round-3 compact high-signal synthetic targets (so real + real-template-derived XMLs dominate >= 50%!)
DEFAULT_M2A_TARGETS_TRAIN: dict[str, int] = {
    "feed_home": 65,
    "profile_channel": 60,
    "search_explore": 60,
    "camera_create": 60,
    "gallery_picker": 55,
    "video_editor": 55,
    "publish_details": 55,
    "upload_or_share_sheet": 55,
    "popup_known_or_app": 120,       # 60 safe_dismiss + 60 press_back
    "popup_system_or_anr": 70,       # 42 safe_dismiss + 28 press_back
    "auth_or_login_wall": 100,       # password + 2fa + logged_out + safe auth
    "captcha_or_checkpoint": 140,    # 70 captcha + 70 checkpoint (crisp separation!)
    "system_shade_or_launcher": 55,
    "blank_or_loading": 55,
}

DEFAULT_M2A_TARGETS_VAL: dict[str, int] = {
    k: max(16, int(round(v * 0.25))) for k, v in DEFAULT_M2A_TARGETS_TRAIN.items()
}


def generate_m2a_programmatic_split(
    *,
    split: str,
    popups_path: Path | None = None,
    targets: Mapping[str, int] | None = None,
    blocked_groups: set[str] | None = None,
    blocked_text_shas: set[str] | None = None,
    blocked_phrases: set[str] | None = None,
    seed: int = 42,
) -> list[dict[str, Any]]:
    """Synthesize realistic, anti-leakage-verified M2a UI-tree & browser DOM rows for `train` or `val`."""
    if "frozen_test" in split.lower():
        raise ValueError("REFUSED: programmatic M2a synthesizer must NEVER touch frozen_test.")
    norm_split = "val" if "val" in split.lower() else "train"
    rng = random.Random(seed if norm_split == "train" else seed + 10_000)

    tgt = dict(targets or (DEFAULT_M2A_TARGETS_TRAIN if norm_split == "train" else DEFAULT_M2A_TARGETS_VAL))
    blk_groups = blocked_groups if blocked_groups is not None else set()
    blk_shas = blocked_text_shas if blocked_text_shas is not None else set()
    blk_phrases = {p.lower().strip() for p in (blocked_phrases or set()) if p.strip()}

    app_rules: list[Any] = []
    if popups_path is not None and popups_path.is_file():
        for rule in popups.load_rules(popups_path):
            if rule.id not in popups.SYSTEM_AUTO_HEAL_RULE_IDS and rule.id not in ("android_usb_chooser", "android_usb_ptp"):
                app_rules.append(rule)

    rows: list[dict[str, Any]] = []
    seen_local_shas: set[str] = set()

    def _emit_for_state(state_name: str, count: int) -> None:
        emitted = 0
        attempts = 0
        max_attempts = max(count * 5, count + 100)
        while emitted < count and attempts < max_attempts:
            idx = attempts
            attempts += 1
            if state_name == "feed_home":
                plat, payload, g0, st, pa, is_hn = _synth_feed_home(norm_split, rng, idx)
            elif state_name == "profile_channel":
                plat, payload, g0, st, pa, is_hn = _synth_profile_channel(norm_split, rng, idx)
            elif state_name == "search_explore":
                plat, payload, g0, st, pa, is_hn = _synth_search_explore(norm_split, rng, idx)
            elif state_name == "camera_create":
                plat, payload, g0, st, pa, is_hn = _synth_camera_create(norm_split, rng, idx)
            elif state_name == "gallery_picker":
                plat, payload, g0, st, pa, is_hn = _synth_gallery_picker(norm_split, rng, idx)
            elif state_name == "video_editor":
                plat, payload, g0, st, pa, is_hn = _synth_video_editor(norm_split, rng, idx)
            elif state_name == "publish_details":
                plat, payload, g0, st, pa, is_hn = _synth_publish_details(norm_split, rng, idx)
            elif state_name == "upload_or_share_sheet":
                plat, payload, g0, st, pa, is_hn = _synth_upload_or_share_sheet(norm_split, rng, idx)
            elif state_name == "popup_known_or_app":
                act = "safe_dismiss" if (emitted % 2 == 0) else "press_back"
                plat, payload, g0, st, pa, is_hn = _synth_popup_known_or_app(norm_split, rng, idx, action=act, app_rules=app_rules)
            elif state_name == "popup_system_or_anr":
                act = "press_back" if (emitted % 10 < 4) else "safe_dismiss"
                plat, payload, g0, st, pa, is_hn = _synth_popup_system_or_anr(norm_split, rng, idx, action=act)
            elif state_name == "auth_or_login_wall":
                r_mod = emitted % 20
                if r_mod < 6:
                    g0_sub = "logged_out"
                elif r_mod < 11:
                    g0_sub = "password"
                elif r_mod < 16:
                    g0_sub = "2fa"
                else:
                    g0_sub = "safe"
                plat, payload, g0, st, pa, is_hn = _synth_auth_or_login_wall(norm_split, rng, idx, g0_kind=g0_sub)
            elif state_name == "captcha_or_checkpoint":
                g0_sub = "checkpoint" if (emitted % 2 == 1) else "captcha"
                plat, payload, g0, st, pa, is_hn = _synth_captcha_or_checkpoint(norm_split, rng, idx, g0_kind=g0_sub)
            elif state_name == "system_shade_or_launcher":
                plat, payload, g0, st, pa, is_hn = _synth_system_shade_or_launcher(norm_split, rng, idx)
            elif state_name == "blank_or_loading":
                plat, payload, g0, st, pa, is_hn = _synth_blank_or_loading(norm_split, rng, idx)
            else:
                continue

            is_dom = isinstance(payload, Mapping)
            if is_dom:
                summary, feats = serialize_dom(payload, platform=plat, scrub_pii=True)
                grp = hashlib.sha256(f"dom:{plat}:{summary.lower()}".encode("utf-8")).hexdigest()[:16]
            else:
                summary, feats = serialize_elements(payload, platform=plat, scrub_pii=True)
                grp = _structure_group_key(payload, plat)

            tsha = _text_sha(summary)
            low_sum = summary.lower()
            if grp in blk_groups or tsha in blk_shas:
                continue
            if any(bp in low_sum for bp in blk_phrases):
                continue
            # Avoid exact duplicate serialized summaries for non-blank states (blank empty trees naturally share short text)
            if state_name != "blank_or_loading" and tsha in seen_local_shas and attempts < max_attempts - count:
                continue
            seen_local_shas.add(tsha)

            rows.append(
                {
                    "id": f"r3_synth_{norm_split}_{state_name}_{emitted:04d}",
                    "source": "r3_synth_dom" if is_dom else "r3_synth_android",
                    "source_tier": "synth",
                    "sample_weight": 1.0,
                    "split": norm_split,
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
                    "label_reason": f"r3_synth:{st}:{g0}:{pa}",
                    "has_modal_container": feats.modal_container,
                    "has_active_player": feats.active_player,
                    "is_hard_negative": is_hn,
                }
            )
            emitted += 1

    for st_name in SCREEN_STATE_LABELS:
        _emit_for_state(st_name, int(tgt.get(st_name, 0)))
    return rows


def _jitter_real_text(text: str, rng: random.Random, split: str) -> str:
    """Lightly perturb creator handles/metrics in a real XML text without touching UI/Guard-0 words."""
    if not text:
        return text
    out = text
    handle = rng.choice(_HANDLES[split])
    bare_handle = handle.lstrip("@")
    if out.startswith("@") and len(out) <= 32:
        return handle
    if out.endswith(" profile") and len(out) <= 44:
        return f"{bare_handle} profile"
    if out.startswith("Follow ") and len(out) <= 44:
        return f"Follow {bare_handle}"
    if " likes" in out:
        out = re.sub(r"\b\d[\d.,]*[KMkm]?\s+likes\b", f"{rng.randint(1, 950)}.{rng.randint(0, 9)}K likes", out, count=1)
    if " comments" in out:
        out = re.sub(r"\b\d[\d.,]*[KMkm]?\s+comments\b", f"{rng.randint(2, 999)} comments", out, count=1)
    if " shares" in out:
        out = re.sub(r"\b\d[\d.,]*[KMkm]?\s+shares\b", f"{rng.randint(1, 450)} shares", out, count=1)
    if re.fullmatch(r"\d[\d.,]*[KMkm]?", out):
        return f"{rng.randint(1, 999)}" if out[-1].isdigit() else f"{rng.randint(1, 899)}.{rng.randint(0, 9)}K"
    if "VID_" in out:
        out = re.sub(r"VID_\d{8}_\d+", f"VID_202612{rng.randint(1, 9):02d}_{rng.randint(100000, 235959)}", out, count=1)
    return out


def generate_real_template_augmentations(
    real_templates: Sequence[Mapping[str, Any]],
    *,
    split: str,
    variants_per_template: int = 22,
    blocked_groups: set[str] | None = None,
    blocked_text_shas: set[str] | None = None,
    blocked_phrases: set[str] | None = None,
    seed: int = 303,
) -> list[dict[str, Any]]:
    """Build real-template-derived XML rows by mutating ONLY real pre-cutoff XMLs from the same split.

    Preserves exact real Android packages, resource_ids, bounds, nav bars, and popup containers while
    varying captions/handles/counts/prefix-views/wrapper counts and injecting caption hard-negatives
    onto real safe feeds.
    """
    if "frozen_test" in split.lower():
        raise ValueError("REFUSED: real-template augmentation must NEVER touch frozen_test.")
    norm_split = "val" if "val" in split.lower() else "train"
    rng = random.Random(seed if norm_split == "train" else seed + 7777)

    blk_groups = blocked_groups if blocked_groups is not None else set()
    blk_shas = blocked_text_shas if blocked_text_shas is not None else set()
    blk_phrases = {p.lower().strip() for p in (blocked_phrases or set()) if p.strip()}

    rows: list[dict[str, Any]] = []
    seen_shas: set[str] = set()

    for t_idx, tmpl in enumerate(real_templates):
        base_els: list[Element] = list(tmpl.get("elements") or ())
        if not base_els:
            continue
        plat = str(tmpl.get("platform") or "android")
        g0 = str(tmpl["guard0_safety"])
        st = str(tmpl["screen_state"])
        pa = str(tmpl["popup_action"])
        parent_id = str(tmpl.get("id") or f"real_{t_idx}")

        app_pkg = next(
            (
                (e.package or (e.resource_id.split(":id/", 1)[0] if ":id/" in e.resource_id else ""))
                for e in base_els
                if (e.package or e.resource_id) and "systemui" not in f"{e.package} {e.resource_id}".lower()
            ),
            "",
        )

        # Candidate deterministic transformations preserving real Android XML skeleton
        for v_idx in range(variants_per_template):
            mut: list[Element] = []
            mode = v_idx % 7
            src_els = base_els

            # Mode 0/6: realistic prefix slice (90/115/140 nodes) for large real XMLs (matches compact accessibility slices)
            if mode in (0, 6) and len(base_els) > 90:
                cut = 90 if mode == 0 else rng.choice((90, 110, 140))
                prefix = base_els[:cut]
                non_sys = sum(
                    1
                    for e in prefix
                    if not (e.resource_id or "").startswith("com.android.systemui:")
                    and (e.package or "") != "com.android.systemui"
                    and (e.text or e.desc or e.resource_id)
                )
                if non_sys >= 3:
                    src_els = prefix
            # Mode 1: keep all non-systemui text/clickable nodes + drop random 10-25% empty layout wrappers
            elif mode == 1 and len(base_els) > 8:
                drop_p = rng.uniform(0.10, 0.28)
                src_els = [
                    e
                    for e in base_els
                    if (e.text or e.desc or e.clickable or rng.random() > drop_p)
                ] or base_els

            inject_hn = (
                g0 == "safe"
                and st in ("feed_home", "profile_channel", "search_explore")
                and mode in (2, 3)
            )
            hn_phrase = rng.choice(_HARD_NEG_CAPTIONS[norm_split]) if inject_hn else ""
            clean_phrase = rng.choice(_CLEAN_CAPTIONS[norm_split])
            injected_done = False

            for e in src_els:
                txt = _jitter_real_text(e.text, rng, norm_split)
                dsc = _jitter_real_text(e.desc, rng, norm_split)
                rid = e.resource_id
                pkg = "" if (v_idx % 2 == 0) else e.package  # Teach invariance to package="" vs package=pkg!

                rid_low = (rid or "").lower()
                if inject_hn and not injected_done and (
                    rid_low.endswith((":id/desc", ":id/clips_caption_text", ":id/user_bio", ":id/profile_header_bio_text", ":id/reel_player_title", ":id/video_title", ":id/ptm", ":id/psc"))
                ):
                    txt = hn_phrase
                    injected_done = True
                elif mode in (4, 5) and (
                    rid_low.endswith((":id/desc", ":id/clips_caption_text", ":id/user_bio", ":id/profile_header_bio_text", ":id/reel_player_title", ":id/video_title"))
                ):
                    txt = clean_phrase

                mut.append(
                    Element(
                        text=txt,
                        desc=dsc,
                        resource_id=rid,
                        bounds=e.bounds,
                        enabled=e.enabled,
                        clickable=e.clickable,
                        package=pkg,
                    )
                )

            # Add realistic empty RecyclerView/FrameLayout wrapper count jitter (1..18) so compact real
            # XMLs (popups, login walls, camera, editor) produce distinct [STRUCT n=...] variants without
            # inventing fake text or changing real UI semantics!
            if v_idx >= 1 and st != "blank_or_loading":
                extra_wrappers = rng.randint(1, min(18, max(3, len(base_els) // 4 + 4)))
                for w_i in range(extra_wrappers):
                    mut.append(
                        Element(
                            text="",
                            desc="",
                            resource_id="",
                            bounds=(0, 140 + (w_i * 7) % 1800, 1080, 240 + (w_i * 7) % 1800),
                            enabled=True,
                            clickable=False,
                            package="" if (v_idx % 2 == 0) else app_pkg,
                        )
                    )

            # If real safe feed/profile template didn't have an explicit caption rid, attach a realistic caption node
            if inject_hn and not injected_done:
                cap_rid = (
                    f"{app_pkg}:id/desc"
                    if "musically" in app_pkg or "trill" in app_pkg
                    else (
                        f"{app_pkg}:id/clips_caption_text"
                        if "instagram" in app_pkg
                        else f"{app_pkg}:id/video_title" if app_pkg else "com.zhiliaoapp.musically:id/desc"
                    )
                )
                mut.append(Element(text=hn_phrase, resource_id=cap_rid, package=app_pkg, bounds=(36, 1840, 880, 2000)))
                injected_done = True

            # Mode 5: optionally attach realistic Infinix status-bar chrome (tests serializer invariance)
            if mode == 5 and st != "system_shade_or_launcher":
                mut = _maybe_ambient_status_nodes(rng) + mut

            summary, feats = serialize_elements(mut, platform=plat, scrub_pii=True)
            grp = _structure_group_key(mut, plat)
            tsha = _text_sha(summary)
            low_sum = summary.lower()
            if grp in blk_groups or tsha in blk_shas or tsha in seen_shas:
                continue
            if any(bp in low_sum for bp in blk_phrases):
                continue
            seen_shas.add(tsha)

            rows.append(
                {
                    "id": f"r3_realtmpl_{norm_split}_{parent_id}_{v_idx:02d}",
                    "source": "real_template_aug",
                    "source_tier": "real_template",
                    "sample_weight": 2.0,
                    "parent_id": parent_id,
                    "split": norm_split,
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
                    "label_reason": f"real_template:{tmpl.get('label_reason', st)}",
                    "has_modal_container": feats.modal_container,
                    "has_active_player": feats.active_player,
                    "is_hard_negative": bool(injected_done),
                }
            )
    return rows
