"""Spaces: one Android user per brand (PLAN §3, §4.2, §4.8).

A space is created fresh, never reused by another brand; deleting the user (not clearing app data) is what gives
the next brand new Android IDs. The owner user (0) is G2G's space and is never wiped, never gets a VPN, and is
always left on the home screen with no space open (§9).
"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass

from .adb import AndroidUser, Phone

log = logging.getLogger("robotapp")

# Stock OEM/Google IMEs preferred over uiautomator's AdbKeyboard.
PREFERRED_STOCK_IMES = (
    "com.facemoji.lite.transsion/com.baidu.simeji.SimejiIME",
    "com.google.android.inputmethod.latin/com.android.inputmethod.latin.LatinIME",
)
ADB_KEYBOARD_IME = "com.github.uiautomator/.AdbKeyboard"

# Apps a US space gets (§4.2 step 5). G2G's owner user already has its own.
SPACE_PACKAGES = (
    "com.zhiliaoapp.musically",
    "com.instagram.android",
    "com.google.android.youtube",
    "io.nekohasekai.sfa",
    "com.android.chrome",  # the leak check needs a browser inside the space (§4.5)
)
# Media permissions granted up front; location and contacts are deliberately NOT granted (§4.2 step 6).
SPACE_PERMISSIONS = (
    "android.permission.READ_MEDIA_VIDEO",
    "android.permission.READ_MEDIA_IMAGES",
    "android.permission.CAMERA",
    "android.permission.RECORD_AUDIO",
)
# OEM background bloatware that spins CPU in secondary spaces; never touched in User 0.
# Meta companion packages (com.facebook.services, com.facebook.appmanager) are intentionally NOT here:
# Instagram actively references both across 16 DEX files and disabling them is an anomaly signal.
SPACE_BLOATWARE = (
    "com.transsion.phonemaster",
    "com.transsion.kolun.assistant",
    "com.transsion.kolun.aiservice",
    "com.transsion.aivoiceassistant",
    "com.transsion.notebook",
)
META_COMPANION_PACKAGES = (
    "com.facebook.services",
    "com.facebook.appmanager",
)


def restore_stock_ime(phone: Phone, user_id: int) -> str | None:
    """Ensure AdbKeyboard is disabled and a stock human soft keyboard is the active IME."""
    chosen: str | None = None
    try:
        raw = phone.shell(f"ime list -a -s --user {user_id}", timeout=15)
        available = [line.strip() for line in raw.splitlines() if line.strip() and "uiautomator" not in line.lower()]
        for pref in PREFERRED_STOCK_IMES:
            if pref in available:
                chosen = pref
                break
        if chosen is None:
            for ime in available:
                if "voice" not in ime.lower() and "autofill" not in ime.lower():
                    chosen = ime
                    break
    except Exception:  # noqa: BLE001 - fall back to known Infinix stock IME
        chosen = None
    if chosen is None:
        chosen = PREFERRED_STOCK_IMES[0]
    cmds = [
        f"ime enable --user {user_id} {chosen} >/dev/null 2>&1",
        f"ime set --user {user_id} {chosen} >/dev/null 2>&1",
        f"ime disable --user {user_id} {ADB_KEYBOARD_IME} >/dev/null 2>&1",
    ]
    try:
        phone.shell(" ; ".join(cmds), timeout=15)
    except Exception:  # noqa: BLE001
        pass
    return chosen


def silence_bloatware(phone: Phone, user_id: int) -> None:
    """Keep secondary spaces quiet and human-shaped: trim OEM bloat, keep Meta services, realistic display/IME/locale."""
    if user_id == 0:
        return
    brightness = random.randint(68, 148)
    timeout_ms = random.choice((120000, 180000, 300000))
    cmd = " ; ".join(
        [
            *(
                f"pm disable-user --user {user_id} {p} >/dev/null 2>&1; am force-stop --user {user_id} {p} >/dev/null 2>&1"
                for p in SPACE_BLOATWARE
            ),
            *(f"pm enable --user {user_id} {p} >/dev/null 2>&1" for p in META_COMPANION_PACKAGES),
            f"settings --user {user_id} put system screen_brightness_mode 1 >/dev/null 2>&1",
            f"settings --user {user_id} put system screen_brightness {brightness} >/dev/null 2>&1",
            f"settings --user {user_id} put system screen_off_timeout {timeout_ms} >/dev/null 2>&1",
            f"settings --user {user_id} put system system_locales en-US >/dev/null 2>&1",
            f"settings --user {user_id} put secure accessibility_enabled 0 >/dev/null 2>&1",
        ]
    )
    try:
        phone.shell(cmd, timeout=15)
    except Exception:  # noqa: BLE001 - best effort; absent OEM packages on other devices are fine
        pass
    restore_stock_ime(phone, user_id)


@dataclass
class Space:
    user_id: int
    name: str
    running: bool = False


class Spaces:
    def __init__(self, phone: Phone) -> None:
        self.phone = phone

    # -- reading -----------------------------------------------------------------------------------
    def list(self) -> list[AndroidUser]:
        return self.phone.users()

    def free_slots(self) -> int:
        return max(0, self.phone.max_users() - len(self.phone.users()))

    def owner_running(self) -> bool:
        return any(u.owner and u.running for u in self.phone.users())

    # -- creating ----------------------------------------------------------------------------------
    def create(self, name: str, packages: tuple[str, ...] = SPACE_PACKAGES) -> Space:
        """Create the user, skip its setup wizard, start it, and put the apps and permissions in place."""
        user_id = self.phone.create_user(name)
        # The setup wizard would block the first open; mark it done and disable the wizard for this user.
        self.phone.settings_put("secure", "user_setup_complete", "1", user_id)
        try:
            self.phone.shell(f"pm disable-user --user {user_id} com.google.android.setupwizard")
        except Exception:  # noqa: BLE001 - absent on some builds, and that is fine
            pass
        self.phone.start_user(user_id)
        self.configure(user_id)
        for package in packages:
            try:
                self.phone.install_existing(package, user_id)
            except Exception as exc:  # noqa: BLE001 - a missing app is reported, not fatal here
                log.warning("could not install %s into user %s: %s", package, user_id, exc)
        self.grant_media(user_id)
        return Space(user_id, name, True)

    def configure(self, user_id: int) -> None:
        """US-shaped settings: location off, English-only locale, realistic timeout, no auto-rotate surprises."""
        self.phone.settings_put("secure", "location_mode", "0", user_id)
        self.phone.settings_put("system", "screen_off_timeout", "180000", user_id)  # 3 min
        self.phone.settings_put("system", "accelerometer_rotation", "0", user_id)
        if user_id != 0:
            self.phone.settings_put("system", "system_locales", "en-US", user_id)
            silence_bloatware(self.phone, user_id)

    def grant_media(self, user_id: int, packages: tuple[str, ...] = SPACE_PACKAGES) -> None:
        for package in packages:
            for permission in SPACE_PERMISSIONS:
                try:
                    self.phone.grant(package, permission, user_id)
                except Exception:  # noqa: BLE001 - an app that does not declare it is not an error
                    pass
            # Allow background execution so the proxy/uploads are not killed (§4.2 step 10).
            # Keep POST_NOTIFICATION consistent with runtime POST_NOTIFICATIONS grants (no appops ignore contradiction).
            try:
                self.phone.appops(package, "RUN_ANY_IN_BACKGROUND", "allow", user_id)
            except Exception:  # noqa: BLE001
                pass

    # -- running -----------------------------------------------------------------------------------
    def start(self, user_id: int) -> None:
        self.phone.start_user(user_id)

    def stop(self, user_id: int) -> None:
        self.phone.stop_user(user_id)

    def switch_to(self, user_id: int) -> None:
        self.phone.switch_user(user_id)

    def leave_owner_front(self) -> None:
        """The state the phone must be left in (§9): owner user in front, no space open."""
        self.phone.switch_user(0)

    # -- deleting ----------------------------------------------------------------------------------
    def delete(self, user_id: int) -> str:
        if user_id == 0:
            raise ValueError("the owner user is never deleted")
        return self.phone.remove_user(user_id)

    def wipe(self, user_id: int) -> None:
        """§4.8: stop it, remove the user. The next brand gets a fresh user with new Android IDs."""
        if user_id == 0:
            raise ValueError("the owner user is never wiped")
        try:
            self.phone.stop_user(user_id)
        except Exception:  # noqa: BLE001 - already stopped is fine
            pass
        self.phone.remove_user(user_id)
