"""Spaces: one Android user per brand (PLAN §3, §4.2, §4.8).

A space is created fresh, never reused by another brand; deleting the user (not clearing app data) is what gives
the next brand new Android IDs. The owner user (0) is G2G's space and is never wiped, never gets a VPN, and is
always left on the home screen with no space open (§9).
"""

from __future__ import annotations

import logging
import random
import re
import time
from dataclasses import dataclass

from .adb import AndroidUser, Phone, _is_fatal_adb_guard, batch_shell

log = logging.getLogger("robotapp")

US_TIME_FORMAT = "12"
# Non-English IME keywords to disable in US Spaces (keep stock English Latin/Simeji only).
_NON_EN_IME_MARKERS = ("pinyin", "zhuyin", "cangjie", "japanese", "korean", "hindi", "arabic", "russian", "indonesian")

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
    "android.permission.POST_NOTIFICATIONS",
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
    """Ensure AdbKeyboard and non-EN IMEs are disabled and a stock English soft keyboard is the active IME."""
    chosen: str | None = None
    non_en_to_disable: list[str] = []
    try:
        raw = phone.shell(f"ime list -a -s --user {user_id}", timeout=15)
        all_imes = [line.strip() for line in raw.splitlines() if line.strip()]
        available = [ime for ime in all_imes if "uiautomator" not in ime.lower()]
        for pref in PREFERRED_STOCK_IMES:
            if pref in available:
                chosen = pref
                break
        if chosen is None:
            for ime in available:
                low = ime.lower()
                if "voice" not in low and "autofill" not in low and not any(m in low for m in _NON_EN_IME_MARKERS):
                    chosen = ime
                    break
        if user_id != 0:
            for ime in all_imes:
                low = ime.lower()
                if ime != chosen and (
                    "adbkeyboard" in low or "uiautomator" in low or any(m in low for m in _NON_EN_IME_MARKERS)
                ):
                    non_en_to_disable.append(ime)
    except Exception:  # noqa: BLE001 - fall back to known Infinix stock IME
        chosen = None
    if chosen is None:
        chosen = PREFERRED_STOCK_IMES[0]
    cmds = [
        f"ime enable --user {user_id} {chosen} >/dev/null 2>&1",
        f"ime set --user {user_id} {chosen} >/dev/null 2>&1",
        f"ime disable --user {user_id} {ADB_KEYBOARD_IME} >/dev/null 2>&1",
        *(f"ime disable --user {user_id} {ime} >/dev/null 2>&1" for ime in non_en_to_disable if ime != ADB_KEYBOARD_IME),
    ]
    try:
        phone.shell(" ; ".join(cmds), timeout=15)
    except Exception:  # noqa: BLE001
        pass
    return chosen


def clean_automation_traces(
    phone: Phone,
    user_id: int | None = None,
    *,
    uninstall_packages: bool = False,
) -> dict[str, object]:
    """Convenience wrapper delegating to `doctor.clean_automation_traces`."""
    from .doctor import clean_automation_traces as _clean

    return _clean(phone, user_id=user_id, uninstall_packages=uninstall_packages)


_KEYGUARD_POLICY_TRUE_MARKERS = (
    "isstatusbarkeyguard=true",
    "iskeyguardshowing=true",
    "mshowinglockscreen=true",
    "mdreaminglockscreen=true",
)
_KEYGUARD_POLICY_FALSE_MARKERS = (
    "isstatusbarkeyguard=false",
    "iskeyguardshowing=false",
    "mshowinglockscreen=false",
)
_KEYGUARD_FOCUS_MARKERS = ("keyguard", "lockscreen", "bouncer")
_SECURE_KEYGUARD_FOCUS_MARKERS = ("bouncer", "keyguardpin", "keyguardpassword", "keyguardpattern")


def _is_secure_bouncer_focus(focus_txt: str) -> bool:
    """True when focused window shows a PIN/password/pattern bouncer that must never be swiped."""
    low = (focus_txt or "").lower()
    return any(marker in low for marker in _SECURE_KEYGUARD_FOCUS_MARKERS)


def _policy_indicates_keyguard(policy_txt: str) -> bool:
    """True only on keyguard-specific `dumpsys window policy` lines (never generic `showing=true`)."""
    for raw_line in (policy_txt or "").splitlines():
        line = raw_line.strip().lower()
        if not line:
            continue
        if any(marker in line for marker in _KEYGUARD_POLICY_TRUE_MARKERS):
            return True
        if "keyguard" in line and "showing=true" in line:
            return True
    return False


def _policy_explicitly_unlocked(policy_txt: str) -> bool:
    """True when `dumpsys window policy` explicitly reports keyguard is off and no keyguard line is true."""
    if _policy_indicates_keyguard(policy_txt):
        return False
    low = (policy_txt or "").lower()
    return any(marker in low for marker in _KEYGUARD_POLICY_FALSE_MARKERS)


def _kg_state(focus_txt: str, policy_txt: str) -> tuple[bool, bool]:
    """Return `(needs_collapse_or_unlock, is_locked_keyguard)` for `(focus_txt, policy_txt)`."""
    f_low = (focus_txt or "").lower()
    is_focus_kg = any(marker in f_low for marker in _KEYGUARD_FOCUS_MARKERS)
    is_policy_kg = _policy_indicates_keyguard(policy_txt)
    if is_focus_kg or is_policy_kg:
        return True, True
    if "notificationshade" in f_low:
        # NotificationShade can host either an unlocked shade or Infinix's sticky lockscreen;
        # treat as unlocked shade whenever policy explicitly reports keyguard is off.
        return True, not _policy_explicitly_unlocked(policy_txt)
    return False, False


def _read_keyguard_state(phone: Phone, *, timeout: float = 10.0) -> tuple[str, str]:
    try:
        focus = phone.focused_window() or ""
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_adb_guard(exc):
            raise
        focus = ""
    if any(marker in focus.lower() for marker in _KEYGUARD_FOCUS_MARKERS):
        return focus, ""
    try:
        policy = phone.shell("dumpsys window policy", timeout=timeout) or ""
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_adb_guard(exc):
            raise
        policy = ""
    return focus, policy


def _keyguard_showing(phone: Phone, *, timeout: float = 10.0) -> bool:
    """True when Android's lock screen / keyguard or notification shade is still covering the display."""
    focus, policy = _read_keyguard_state(phone, timeout=timeout)
    needs_action, _ = _kg_state(focus, policy)
    return needs_action


def wake_screen_stealth(
    phone: Phone,
    user_id: int = 0,
    *,
    extend_timeout_ms: int | None = None,
    sleep=time.sleep,
    deadline: float | None = None,
    clock=time.monotonic,
) -> str | None:
    """Wake the display WITHOUT `svc power stayon true` (keeps `stay_on_while_plugged_in=0` always).

    Optionally extends `screen_off_timeout` for the sitting and returns the previous timeout value so
    the caller can restore it in `finally` via `restore_screen_timeout`. Always collapses the status bar
    alone first and re-checks keyguard state before ever issuing a lockscreen swipe-up so unlocked
    notification shades never cause blind swipes on underlying apps.
    """
    previous_timeout: str | None = None

    def _rem() -> float | None:
        if deadline is None:
            return None
        return float(deadline) - float(clock())

    def _timeout(cap: float) -> float | None:
        rem = _rem()
        if rem is None:
            return cap
        if rem <= 0.0:
            return None
        return min(cap, rem)

    def _sleep_bounded(seconds: float) -> bool:
        rem = _rem()
        if rem is not None:
            if rem <= 0.0:
                return False
            seconds = min(seconds, rem)
        if seconds > 0.0:
            sleep(seconds)
        rem_after = _rem()
        return rem_after is None or rem_after > 0.0

    cmds: list[str] = []
    if extend_timeout_ms is not None and extend_timeout_ms > 0:
        cmds.append(f"settings --user {user_id} get system screen_off_timeout")
        cmds.append(f"settings --user {user_id} put system screen_off_timeout {int(extend_timeout_ms)}")
    cmds.extend([
        "input keyevent KEYCODE_WAKEUP",
        "wm dismiss-keyguard",
        "dumpsys window | grep -E 'mCurrentFocus|mFocusedWindow'",
        "dumpsys window policy",
    ])
    init_to = _timeout(15.0)
    if init_to is None:
        return previous_timeout
    batched = batch_shell(phone, cmds, timeout=init_to)
    if batched is not None:
        idx = 2 if (extend_timeout_ms is not None and extend_timeout_ms > 0) else 0
        if idx and batched[0].strip().isdigit():
            previous_timeout = batched[0].strip()

        focus_out, policy_out = batched[idx + 2], batched[idx + 3]
        for _ in range(3):
            if _is_secure_bouncer_focus(focus_out):
                from .errors import NonRecoverableStop

                raise NonRecoverableStop(
                    "screen locked with PIN/pattern/bouncer",
                    scope="phone",
                    kind="needs_human",
                )
            needs_action, _ = _kg_state(focus_out, policy_out)
            if not needs_action:
                break
            to = _timeout(10.0)
            if to is None:
                break
            try:
                phone.shell("cmd statusbar collapse", timeout=to)
            except Exception as exc:  # noqa: BLE001 - best effort
                if _is_fatal_adb_guard(exc):
                    raise
                log.warning("could not collapse statusbar: %s", exc)
            to = _timeout(10.0)
            if to is None:
                break
            recheck = batch_shell(
                phone,
                ["dumpsys window | grep -E 'mCurrentFocus|mFocusedWindow'", "dumpsys window policy"],
                timeout=to,
            )
            if recheck is None:
                break
            focus_out, policy_out = recheck[0], recheck[1]
            if _is_secure_bouncer_focus(focus_out):
                from .errors import NonRecoverableStop

                raise NonRecoverableStop(
                    "screen locked with PIN/pattern/bouncer",
                    scope="phone",
                    kind="needs_human",
                )
            needs_action, is_locked = _kg_state(focus_out, policy_out)
            if not needs_action or not is_locked:
                break
            for command in (
                "input swipe 540 1900 540 600 250",
                "input keyevent KEYCODE_MENU",
                "wm dismiss-keyguard",
            ):
                to = _timeout(10.0)
                if to is None:
                    return previous_timeout
                try:
                    phone.shell(command, timeout=to)
                except Exception as exc:  # noqa: BLE001 - best effort
                    if _is_fatal_adb_guard(exc):
                        raise
                    log.warning("could not dismiss keyguard (%s): %s", command, exc)
            if not _sleep_bounded(0.4):
                break
            to = _timeout(10.0)
            if to is None:
                break
            recheck_after = batch_shell(
                phone,
                ["dumpsys window | grep -E 'mCurrentFocus|mFocusedWindow'", "dumpsys window policy"],
                timeout=to,
            )
            if recheck_after is None:
                break
            focus_out, policy_out = recheck_after[0], recheck_after[1]
        return previous_timeout

    if extend_timeout_ms is not None and extend_timeout_ms > 0:
        if _timeout(10.0) is None:
            return previous_timeout
        try:
            raw = phone.settings_get("system", "screen_off_timeout", user_id).strip()
            if raw.isdigit():
                previous_timeout = raw
            phone.settings_put("system", "screen_off_timeout", str(int(extend_timeout_ms)), user_id)
        except Exception as exc:  # noqa: BLE001 - best effort
            if _is_fatal_adb_guard(exc):
                raise
    for command in ("input keyevent KEYCODE_WAKEUP", "wm dismiss-keyguard"):
        to = _timeout(10.0)
        if to is None:
            return previous_timeout
        try:
            phone.shell(command, timeout=to)
        except Exception as exc:  # noqa: BLE001 - best effort
            if _is_fatal_adb_guard(exc):
                raise
            log.warning("could not wake the screen (%s): %s", command, exc)
    for _ in range(3):
        to = _timeout(10.0)
        if to is None:
            break
        focus_out, policy_out = _read_keyguard_state(phone, timeout=to)
        if _is_secure_bouncer_focus(focus_out):
            from .errors import NonRecoverableStop

            raise NonRecoverableStop(
                "screen locked with PIN/pattern/bouncer",
                scope="phone",
                kind="needs_human",
            )
        needs_action, _ = _kg_state(focus_out, policy_out)
        if not needs_action:
            break
        to = _timeout(10.0)
        if to is None:
            break
        try:
            phone.shell("cmd statusbar collapse", timeout=to)
        except Exception as exc:  # noqa: BLE001 - best effort
            if _is_fatal_adb_guard(exc):
                raise
            log.warning("could not collapse statusbar: %s", exc)
        to = _timeout(10.0)
        if to is None:
            break
        focus_out, policy_out = _read_keyguard_state(phone, timeout=to)
        if _is_secure_bouncer_focus(focus_out):
            from .errors import NonRecoverableStop

            raise NonRecoverableStop(
                "screen locked with PIN/pattern/bouncer",
                scope="phone",
                kind="needs_human",
            )
        needs_action, is_locked = _kg_state(focus_out, policy_out)
        if not needs_action or not is_locked:
            break
        for command in (
            "input swipe 540 1900 540 600 250",
            "input keyevent KEYCODE_MENU",
            "wm dismiss-keyguard",
        ):
            to = _timeout(10.0)
            if to is None:
                return previous_timeout
            try:
                phone.shell(command, timeout=to)
            except Exception as exc:  # noqa: BLE001 - best effort
                if _is_fatal_adb_guard(exc):
                    raise
                log.warning("could not dismiss keyguard (%s): %s", command, exc)
        if not _sleep_bounded(0.4):
            break
    return previous_timeout


def restore_screen_timeout(phone: Phone, user_id: int, previous_timeout: str | None) -> None:
    """Restore previous `screen_off_timeout` and ensure `stay_on_while_plugged_in` stays 0."""
    if previous_timeout and previous_timeout.isdigit():
        if batch_shell(
            phone,
            [
                f"settings --user {user_id} put system screen_off_timeout {previous_timeout}",
                "settings put global stay_on_while_plugged_in 0",
            ],
            timeout=10,
        ) is not None:
            return
        try:
            phone.settings_put("system", "screen_off_timeout", previous_timeout, user_id)
        except Exception:  # noqa: BLE001
            pass
    try:
        phone.shell("settings put global stay_on_while_plugged_in 0", timeout=10)
    except Exception:  # noqa: BLE001
        pass


def _wifi_is_connected(phone: Phone) -> bool:
    try:
        out = phone.shell("cmd wifi status", timeout=10) or ""
        if "wifi is connected" in out.lower():
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        out = phone.shell("dumpsys connectivity | grep -i -E 'WIFI CONNECTED|TRANSPORT_WIFI'", timeout=10) or ""
        if "wifi connected" in out.lower() or "transport_wifi" in out.lower():
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def enforce_radio_hygiene(
    phone: Phone,
    user_id: int | None = None,
    *,
    wait_wifi_s: float = 15.0,
    sleep=time.sleep,
) -> dict[str, object]:
    """Enforce Airplane Mode ON + Wi-Fi ON, Location/Wi-Fi/BT scanning OFF, and US 12h/EN locale hygiene.

    Keeping Airplane Mode ON with Wi-Fi ON stops the cellular baseband from scanning local Indonesia
    MCC 510 towers (`getNetworkCountryIso="id"`).
    """
    from .vpn import read_http_proxy

    problems: list[str] = []
    # 1. Airplane Mode ON -> Wi-Fi ON (order matters: enabling airplane mode toggles Wi-Fi off first).
    phone.shell("settings put global airplane_mode_on 1", timeout=10)
    try:
        phone.shell("cmd connectivity airplane-mode enable", timeout=15)
    except Exception:  # noqa: BLE001 - fallback broadcast on older Android builds
        try:
            phone.shell(
                "am broadcast -a android.intent.action.AIRPLANE_MODE --ez state true",
                timeout=10,
            )
        except Exception:  # noqa: BLE001
            pass
    phone.shell("svc wifi enable", timeout=15)

    wifi_connected = _wifi_is_connected(phone)
    if not wifi_connected and wait_wifi_s > 0:
        deadline = time.monotonic() + float(wait_wifi_s)
        while time.monotonic() < deadline:
            sleep(1.0)
            wifi_connected = _wifi_is_connected(phone)
            if wifi_connected:
                break
    if not wifi_connected:
        problems.append("Wi-Fi did not reconnect after enabling Airplane Mode + Wi-Fi")

    # 2. Disable background Wi-Fi/BLE scanning and location services.
    phone.shell("settings put global wifi_scan_always_enabled 0", timeout=10)
    phone.shell("settings put global ble_scan_always_enabled 0", timeout=10)
    target_user = 0 if user_id is None else user_id
    phone.settings_put("secure", "location_mode", "0", target_user)

    ime_chosen: str | None = None
    if user_id is not None and user_id != 0:
        phone.settings_put("system", "time_12_24", US_TIME_FORMAT, user_id)
        phone.settings_put("system", "system_locales", "en-US", user_id)
        ime_chosen = restore_stock_ime(phone, user_id)

    # 3. Verify readback and hard-check global http_proxy is unset.
    airplane_val = (phone.shell("settings get global airplane_mode_on", timeout=10) or "").strip()
    wifi_scan_val = (phone.shell("settings get global wifi_scan_always_enabled", timeout=10) or "").strip()
    ble_scan_val = (phone.shell("settings get global ble_scan_always_enabled", timeout=10) or "").strip()
    loc_val = phone.settings_get("secure", "location_mode", target_user).strip()
    http_proxy_val = read_http_proxy(phone)

    if airplane_val and airplane_val != "1":
        problems.append(f"airplane_mode_on is {airplane_val!r}, expected '1'")
    if wifi_scan_val and wifi_scan_val != "0":
        problems.append(f"wifi_scan_always_enabled is {wifi_scan_val!r}, expected '0'")
    if ble_scan_val and ble_scan_val != "0":
        problems.append(f"ble_scan_always_enabled is {ble_scan_val!r}, expected '0'")
    if loc_val and loc_val != "0":
        problems.append(f"location_mode is {loc_val!r}, expected '0'")
    if http_proxy_val:
        problems.append(f"global http_proxy is set ({http_proxy_val!r}): Is-Mockip: 1 risk")

    return {
        "ok": not problems,
        "airplane_mode_on": airplane_val or "1",
        "wifi_connected": wifi_connected,
        "location_mode": loc_val or "0",
        "wifi_scan_always_enabled": wifi_scan_val or "0",
        "ble_scan_always_enabled": ble_scan_val or "0",
        "time_12_24": US_TIME_FORMAT if (user_id is not None and user_id != 0) else "",
        "ime": ime_chosen,
        "http_proxy": http_proxy_val,
        "problems": problems,
    }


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
            f"settings --user {user_id} put system time_12_24 {US_TIME_FORMAT} >/dev/null 2>&1",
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
        """US-shaped settings: location off, English-only 12h locale, realistic timeout, no background Wi-Fi/BT scans."""
        self.phone.settings_put("secure", "location_mode", "0", user_id)
        self.phone.settings_put("system", "screen_off_timeout", "180000", user_id)  # 3 min
        self.phone.settings_put("system", "accelerometer_rotation", "0", user_id)
        try:
            self.phone.shell("settings put global wifi_scan_always_enabled 0", timeout=10)
            self.phone.shell("settings put global ble_scan_always_enabled 0", timeout=10)
        except Exception:  # noqa: BLE001
            pass
        if user_id != 0:
            self.phone.settings_put("system", "system_locales", "en-US", user_id)
            self.phone.settings_put("system", "time_12_24", US_TIME_FORMAT, user_id)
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
