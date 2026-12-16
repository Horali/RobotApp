"""Unit tests for batched shell guards across permissions, vpn, spaces, timezone, and recovery."""

from __future__ import annotations

from robotapp import recovery, spaces, timezone as tz_mod, vpn
from robotapp.post import permissions


class _StubBatchPhone:
    SUPPORTS_SHELL_BATCH = True

    def __init__(self, *, keyguard_once: bool = False) -> None:
        self.calls: list[str] = []
        self._kg_left = 1 if keyguard_once else 0

    def shell(self, command: str, timeout: int = 20) -> str:
        self.calls.append(command)
        out: list[str] = []
        for p in [x.strip() for x in command.split(";")]:
            if p.startswith("echo "):
                out.append(p[5:].strip())
            elif "dumpsys connectivity" in p:
                out.append("NetworkAgentInfo{TRANSPORT_VPN VPN CONNECTED OwnerUid: 1010010}")
            elif "always_on_vpn_app" in p:
                out.append(vpn.SFA_PACKAGE)
            elif "always_on_vpn_lockdown" in p:
                out.append("1")
            elif p.startswith("ps -A"):
                out.append(f"UID ARGS\n1010010 {vpn.SFA_PACKAGE}")
            elif "http_proxy" in p:
                out.append(":0")
            elif "screen_off_timeout" in p and " get " in p:
                out.append("60000")
            elif "dumpsys window policy" in p:
                out.append("isKeyguardShowing=true" if self._kg_left > 0 else "isKeyguardShowing=false")
                self._kg_left = max(0, self._kg_left - 1)
            elif "dumpsys battery" in p:
                out.append("level: 80\ntemperature: 330\nstatus: 2")
            elif "mCurrentFocus" in p:
                out.append("mCurrentFocus=Window{u10 com.instagram.android/.MainActivity}")
            elif "persist.sys.timezone" in p:
                out.append("America/New_York")
        return "\n".join(out)


def test_permissions_vpn_timezone_spaces_and_guard0_batch_shell() -> None:
    phone = _StubBatchPhone(keyguard_once=True)
    permissions.grant_all(phone, "com.instagram.android", 10)
    permissions.grant_all(phone, "com.instagram.android", 10)
    assert len(phone.calls) == 1

    st = vpn.vpn_state(phone, 10)
    assert st["up"] is True and st["lockdown"] is True and st["sfa_alive"] is True
    assert vpn.read_http_proxy(phone) == ""
    assert tz_mod.set_zone(phone, "America/New_York") == "America/New_York"
    tz_mod.freeze_g2g(phone)
    assert any("am force-stop --user 0" in c for c in phone.calls)

    sleeps: list[float] = []
    prev = spaces.wake_screen_stealth(phone, user_id=10, extend_timeout_ms=1_800_000, sleep=sleeps.append)
    assert prev == "60000"
    # H-C17-2: collapse statusbar alone first and never chain KEYCODE_MENU/input swipe in the same command.
    assert any(c.strip() == "cmd statusbar collapse" for c in phone.calls)
    assert not any("cmd statusbar collapse" in c and "KEYCODE_MENU" in c for c in phone.calls)
    spaces.restore_screen_timeout(phone, 10, prev)

    before_g0 = len(phone.calls)
    assert recovery.detect_non_recoverable(phone, []) is None
    assert len(phone.calls) - before_g0 == 1
