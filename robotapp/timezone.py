"""The phone's time zone, and the two rules that keep the flips invisible (PLAN §4.6).

The zone is phone-wide. The robot switches it to New York for the US sittings and back to Jakarta right after,
twice a day, both inside the window. Before switching to New York it force-stops G2G's apps in the owner user,
so they never see the jump: a force-stopped app gets no broadcasts and no push until it is opened again.
"""

from __future__ import annotations

from .adb import Phone, batch_shell

JAKARTA = "Asia/Jakarta"
NEW_YORK = "America/New_York"
# G2G's apps in the owner user: they must not see the time zone jump (§4.6 step 2).
G2G_APPS = ("com.ss.android.ugc.trill", "com.google.android.youtube")


def disable_auto_detection(phone: Phone) -> None:
    """One-time setup (§4.1 step 5): the zone must stay where the robot puts it."""
    for command in (
        "cmd time_zone_detector set_auto_detection_enabled false",
        "cmd time_zone_detector set_geo_detection_enabled false",
    ):
        try:
            phone.shell(command)
        except Exception:  # noqa: BLE001 - older builds have no such command; the zone still changes
            pass


def set_zone(phone: Phone, zone: str) -> str:
    """Set and verify. Also syncs OEM global timezone keys (family_timezone, roam_timezone)."""
    batched = batch_shell(
        phone,
        [
            f"cmd alarm set-timezone {zone}",
            "getprop persist.sys.timezone",
            f"settings put global family_timezone {zone} >/dev/null 2>&1",
            f"settings put global roam_timezone {zone} >/dev/null 2>&1",
        ],
        timeout=15,
    )
    if batched is not None:
        actual = batched[1].strip()
        if actual != zone:
            raise RuntimeError(f"the time zone did not change: asked for {zone}, phone says {actual}")
        return actual
    phone.set_timezone(zone)
    actual = phone.timezone()
    if actual != zone:
        raise RuntimeError(f"the time zone did not change: asked for {zone}, phone says {actual}")
    for key in ("family_timezone", "roam_timezone"):
        try:
            phone.shell(f"settings put global {key} {zone}", timeout=10)
        except Exception:  # noqa: BLE001 - OEM-specific settings keys are best-effort
            pass
    return actual


def stop_secondary_spaces(phone: Phone) -> list[int]:
    """Stop all running secondary brand Spaces via `am stop-user -f` before any global timezone flip.

    `persist.sys.timezone` is device-wide and broadcasts `ACTION_TIMEZONE_CHANGED` to every running
    user. Stopping secondary Spaces first prevents TikTok/IG/YT from seeing Indonesia<->US jumps.
    """
    stopped: list[int] = []
    prev_user = 0
    try:
        prev_user = phone.current_user()
        if prev_user != 0:
            phone.switch_user(0)
    except Exception:  # noqa: BLE001 - best effort; stop_user may still succeed on background spaces
        pass
    to_stop: list[int] = []
    try:
        for u in phone.users():
            if not u.owner and u.running:
                to_stop.append(u.id)
    except Exception:  # noqa: BLE001 - unreadable user list should not crash timezone switch
        pass
    if prev_user != 0 and prev_user not in to_stop:
        to_stop.insert(0, prev_user)
    for uid in to_stop:
        try:
            phone.stop_user(uid)
            stopped.append(uid)
        except Exception:  # noqa: BLE001 - already stopped or busy is fine
            pass
    return stopped


def freeze_g2g(phone: Phone) -> None:
    if batch_shell(phone, [f"am force-stop --user 0 {pkg}" for pkg in G2G_APPS], timeout=15) is not None:
        return
    for package in G2G_APPS:
        try:
            phone.force_stop(package, user=0)
        except Exception:  # noqa: BLE001 - an app that is not running is already fine
            pass


def to_us(phone: Phone, zone: str = NEW_YORK) -> str:
    stop_secondary_spaces(phone)
    freeze_g2g(phone)
    return set_zone(phone, zone or NEW_YORK)


def to_jakarta(phone: Phone) -> str:
    stop_secondary_spaces(phone)
    return set_zone(phone, JAKARTA)
