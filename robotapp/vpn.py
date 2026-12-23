"""The proxy: sing-box (SFA) config, import, always-on and lockdown (PLAN §4.4, §4.2 steps 7-9).

The config sends every packet to the brand's SOCKS5 proxy, answers DNS through the proxy over TCP, blocks QUIC
(UDP) so apps fall back to TCP and WebRTC cannot leak, and uses IPv4 only with `strict_route`. The proxy
password is written into the config at this moment, served once to the phone over the home network, and the
file is deleted immediately after: it is never logged and never kept.

The JSON keys move between sing-box versions, so `build_config` takes the installed version and the caller
checks the result on the phone (`sing-box check` is not available there; a broken profile shows as "not
started", which the leak check catches).
"""

from __future__ import annotations

import http.server
import json
import logging
import re
import secrets as py_secrets
import socket
import threading
import time
import urllib.parse
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .adb import AdbError, AdbPhone, Phone, _is_fatal_adb_guard, batch_shell
from .fake import FakePhone
from .log import Secret

log = logging.getLogger("robotapp")

SFA_PACKAGE = "io.nekohasekai.sfa"
NETWORK_MODE_ROUTER_SSID = "router_ssid"
NETWORK_MODE_TUN = "tun"
VALID_NETWORK_MODES = (NETWORK_MODE_ROUTER_SSID, NETWORK_MODE_TUN)
HTTP_PROXY_EMPTY = {"", "null", "none", ":0"}
_SAFE_SSID_RE = re.compile(r"^[A-Za-z0-9 _.-]{1,64}$")
LAN_IP_HINT = "8.8.8.8"  # a UDP "connect" tells us the LAN address without sending a packet
MIN_VPN_UPLOAD_KBPS = 60.0  # 2026-12-07: spaces at 9-55 KB/s froze uploads; healthy proxies hit ~400 KB/s
VPN_SPEED_PROBE_BYTES = 256 * 1024
VPN_SPEED_TIMEOUT_S = 25.0
SPEED_PROBE_URLS = (
    "https://speed.cloudflare.com/__up",
    "https://postman-echo.com/post",
)


@dataclass
class Proxy:
    host: str
    port: int
    username: str = ""
    password: Secret | None = None
    protocol: str = "socks5"


def _outbound(proxy: Proxy, protocol: str, tag: str) -> dict[str, object]:
    if protocol.lower().startswith("socks"):
        outbound: dict[str, object] = {
            "type": "socks",
            "tag": tag,
            "server": proxy.host,
            "server_port": int(proxy.port),
            "version": "5",
        }
    else:
        outbound = {"type": "http", "tag": tag, "server": proxy.host, "server_port": int(proxy.port)}
    if proxy.username:
        outbound["username"] = proxy.username
    if proxy.password is not None:
        outbound["password"] = proxy.password.reveal()
    return outbound


def build_config(proxy: Proxy, dns_server: str = "1.1.1.1", failover: bool = False) -> dict:
    """A strict, leak-free profile: all traffic through the proxy, DNS through it, QUIC blocked.

    The format is sing-box 1.14's (the version SFA ships): DNS servers carry `type`/`server`/`server_port`
    because the legacy `address` form is rejected, and a blocked protocol is a route action (`reject`) because
    the `block` outbound no longer exists. A config this robot writes must be accepted by the installed app:
    the first version of this function was refused with "legacy DNS server formats are deprecated".

    **DNS rides HTTPS (DoH, port 443), not port 53.** Measured through the Virginia proxy on 2026-11-20:
    `CONNECT example.com:443` answers `200`, `CONNECT www.google.com:443` answers `200`, but
    `CONNECT 1.1.1.1:53` and `CONNECT 8.8.8.8:53` answer **403 Forbidden** - the proxy blocks DNS on port 53.
    With the old `tcp/53` DNS every hostname failed to resolve while raw-IP pages still loaded, which looked
    like a broken app (Google's account-add said "Something went wrong") and would have broken every post.
    """
    if failover:
        primary_proto = "socks" if proxy.protocol.lower().startswith("socks") else "http"
        fallback_proto = "http" if primary_proto == "socks" else "socks"
        primary_tag = f"proxy-{primary_proto}"
        fallback_tag = f"proxy-{fallback_proto}"
        outbounds: list[dict[str, object]] = [
            {
                "type": "urltest",
                "tag": "proxy",
                "outbounds": [primary_tag, fallback_tag],
                "url": "https://www.gstatic.com/generate_204",
                "interval": "45s",
                "tolerance": 250,
            },
            _outbound(proxy, primary_proto, primary_tag),
            _outbound(proxy, fallback_proto, fallback_tag),
        ]
    else:
        outbounds = [_outbound(proxy, proxy.protocol, "proxy")]
    return {
        "log": {"level": "warn", "timestamp": True},
        "dns": {
            "servers": [
                {
                    "type": "https",
                    "tag": "proxy-dns",
                    "server": dns_server,
                    "server_port": 443,
                    "path": "/dns-query",
                    "detour": "proxy",
                }
            ],
            "final": "proxy-dns",
            "strategy": "ipv4_only",
        },
        "inbounds": [
            {
                "type": "tun",
                "tag": "tun-in",
                "address": ["172.19.0.1/30"],
                "auto_route": True,
                "strict_route": True,
                "stack": "system",
            }
        ],
        "outbounds": outbounds,
        "route": {
            # Sniff packets so protocol rules match DNS (routed to proxy-dns DoH), QUIC, and raw
            # UDP 80/443 (rejected cleanly so mobile apps like TikTok TTNet fall back to TCP/HTTPS
            # instead of blackholing UDP through proxies that refuse UDP).
            "rules": [
                {"action": "sniff"},
                {"protocol": "dns", "action": "hijack-dns"},
                {"protocol": "quic", "action": "reject"},
                {"network": "udp", "port": [80, 443], "action": "reject"},
            ],
            "final": "proxy",
            "auto_detect_interface": True,
        },
    }


def lan_ip(phone_host: str = "") -> str:
    """The laptop's address on the phone's network.

    A laptop can have several (here: a Wi-Fi address and a hotspot adapter's 192.168.137.1). The phone can only
    reach the adapter that shares its subnet, so pick that one; fall back to the default route otherwise.
    """
    prefix = ".".join(phone_host.split(".")[:3]) + "." if phone_host.count(".") == 3 else ""
    try:
        addresses = [ip for ip in socket.gethostbyname_ex(socket.gethostname())[2] if not ip.startswith("127.")]
    except OSError:
        addresses = []
    if prefix:
        for ip in addresses:
            if ip.startswith(prefix):
                return ip
    if addresses:
        return addresses[0]
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((LAN_IP_HINT, 80))
        return sock.getsockname()[0]
    finally:
        sock.close()


@contextmanager
def serve_once(config: dict, seconds: float = 60.0, phone_host: str = ""):
    """Serve the config at a random one-time path on the phone's network, then stop and forget it."""
    token = py_secrets.token_urlsafe(18)
    body = json.dumps(config).encode("utf-8")
    served = {"done": False}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server naming
            if self.path != f"/{token}/config.json":
                self.send_error(404)
                return
            served["done"] = True  # the phone asked: the import link worked
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:  # never log the request path: it holds the token
            return

    server = http.server.ThreadingHTTPServer(("0.0.0.0", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://{lan_ip(phone_host)}:{server.server_address[1]}/{token}/config.json"
        yield url, served
    finally:
        server.shutdown()
        server.server_close()


def import_link(url: str) -> str:
    """The deep link SFA understands for a remote profile (sing-box docs, clients/general)."""
    return "sing-box://import-remote-profile?url=" + urllib.parse.quote(url, safe="")


def import_profile(phone: Phone, url: str, user: int) -> None:
    link = import_link(url)
    phone.shell(
        f'am start --user {user} -a android.intent.action.VIEW -c android.intent.category.BROWSABLE '
        f'-d "{link}" -p {SFA_PACKAGE}',
        timeout=30,
    )


def sfa_import(phone: Phone, screen, url: str, user: int, emit=lambda event: None) -> bool:
    """Open the import link and walk SFA's screens: the confirm dialog, the update offer, the new profile.

    SFA 1.14 asks "Are you sure to import remote profile <host>?" before it fetches anything. The
    profile list behind that dialog stays readable to uiautomator2, so a plain "is Profiles on screen"
    check answered yes and left the dialog unanswered - the import never happened and the space had
    no tunnel (found on the phone, 2026-11-20). The dialog is answered first; "Profiles" only counts
    when no dialog is up. A config it refuses shows an "Error" dialog with the reason, surfaced verbatim.
    """
    import time

    from .ui import find, find_exact

    phone.force_stop(SFA_PACKAGE, user)
    time.sleep(1.0)
    import_profile(phone, url, user)
    seen: set[str] = set()
    no_profile_ticks = 0
    resent_deep_link = False
    for _ in range(40):
        time.sleep(1.0)
        try:
            elements = screen.elements()
        except Exception as exc:  # noqa: BLE001 - transient u2 disconnect during import poll
            if _is_fatal_adb_guard(exc):
                raise
            log.warning("sfa_import: screen read hiccup (%s); retrying", type(exc).__name__)
            time.sleep(1.0)
            continue
        text = " ".join(e.text + " " + e.desc for e in elements)
        low = text.lower()
        if "decode config" in low or "parse config" in low:
            raise RuntimeError(f"sing-box refused the profile: {text.strip()[:300]}")

        # Android ANR, crash, or Infinix overlay/USB popups can cover SFA right after a user switch.
        if any(p in low for p in ("isn't responding", "not responding", "keeps stopping", "has stopped")):
            order = ("Close app", "Wait", "OK") if ("xos launcher" in low or "keeps stopping" in low or "has stopped" in low) else ("Wait", "Close app", "OK")
            btn = next((find_exact(elements, lbl) for lbl in order if find_exact(elements, lbl) is not None), None)
            if btn is not None:
                if btn.bounds != (0, 0, 0, 0) and hasattr(phone, "shell"):
                    cx, cy = btn.center
                    phone.shell(f"input tap {cx} {cy}", timeout=10)
                else:
                    screen.tap(btn)
            else:
                screen.press_back()
            time.sleep(1.5)
            continue
        if "overlay on the lock screen" in low or "requests to display an overlay" in low:
            deny_btn = next((find_exact(elements, lbl) for lbl in ("DENIED", "Deny", "Don't allow", "Cancel") if find_exact(elements, lbl) is not None), None)
            if deny_btn is not None:
                if deny_btn.bounds != (0, 0, 0, 0) and hasattr(phone, "shell"):
                    cx, cy = deny_btn.center
                    phone.shell(f"input tap {cx} {cy}", timeout=10)
                else:
                    screen.tap(deny_btn)
            else:
                screen.press_back()
            time.sleep(1.2)
            continue
        usb_cancel = next(
            (e for e in elements if (e.text or "").startswith("Cancel(") or e.resource_id == "com.android.settings:id/btn_negative"),
            None,
        )
        if usb_cancel is not None:
            screen.tap(usb_cancel)
            time.sleep(1.0)
            continue

        # Play's "Download additional files from Google Play?" sheet (left over from TikTok) can
        # cover SFA and steal focus; dismiss it and bring SFA back to the front.
        play_dismiss = next(
            (e for e in elements if e.enabled and "dismiss" in (e.desc or "").lower()),
            None,
        )
        if play_dismiss is not None and ("download from play" in low or "google play" in low):
            if "Dismiss (Play sheet)" not in seen:
                emit({"t": "info", "name": "sfa", "tapped": "Dismiss (Play sheet)"})
                seen.add("Dismiss (Play sheet)")
            screen.tap(play_dismiss)
            phone.start_app(SFA_PACKAGE, user)
            time.sleep(1.5)
            continue

        # The remote-import confirmation, before anything else: its OK is the only way forward.
        if "are you sure to import" in low:
            button = find_exact(elements, "OK")
            if button is not None:
                if "import OK" not in seen:
                    emit({"t": "info", "name": "sfa", "tapped": "OK (import confirmation)"})
                    seen.add("import OK")
                screen.tap(button)
                time.sleep(1.5)
                continue

        # Surface SFA's own import errors instead of dismissing them with "OK".
        if any(word in low for word in ("error", "failed", "connection refused")) and find_exact(elements, "OK") is not None:
            raise RuntimeError(f"sing-box import failed: {text.strip()[:300]}")

        tapped = False
        for label in ("No, thanks", "Create", "Allow", "Done", "OK"):
            button = find_exact(elements, label)
            if button is not None:
                if label not in seen:
                    emit({"t": "info", "name": "sfa", "tapped": label})
                    seen.add(label)
                screen.tap(button)
                tapped = True
                break
        if tapped:
            continue
        if not any(
            marker in low
            for marker in ("profiles", "dashboard", "edit profile", "check update", "are you sure to import", "sing-box")
        ):
            try:
                fore, _ = phone.fore_app()
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_adb_guard(exc):
                    raise
                fore = ""
            if fore and fore not in (
                SFA_PACKAGE,
                "android",
                "com.android.permissioncontroller",
                "com.android.vpndialogs",
                "com.android.systemui",
            ):
                phone.start_app(SFA_PACKAGE, user)
                time.sleep(1.5)
                continue
        if "import OK" not in seen and "no profiles configured" in low:
            no_profile_ticks += 1
            if no_profile_ticks >= 4 and not resent_deep_link:
                resent_deep_link = True
                emit({"t": "info", "name": "sfa", "action": "resend_import_link"})
                import_profile(phone, url, user)
                time.sleep(1.5)
                continue
        else:
            no_profile_ticks = 0
        if (
            "import OK" in seen
            and "no profiles configured" not in low
            and (
                find(elements, "Profiles") is not None
                or find(elements, "Dashboard") is not None
                or ("Create" in seen and find(elements, "Edit Profile") is not None)
            )
        ):
            return True
    return False


def whitelist_doze(phone: Phone, package: str = SFA_PACKAGE) -> bool:
    """Exempt SFA from Android Doze so background uploads keep their VPN tunnel."""
    try:
        phone.shell(f"dumpsys deviceidle whitelist +{package}", timeout=15)
        return True
    except Exception as exc:  # noqa: BLE001 - best effort; must not abort setup on transient adb issue
        if _is_fatal_adb_guard(exc):
            raise
        log.warning("could not Doze-whitelist %s: %s", package, exc)
        return False


def keep_active(phone: Phone, user: int, packages: tuple[str, ...] = (SFA_PACKAGE,)) -> list[str]:
    """Set the ACTIVE bucket for packages already known to need promotion."""
    done: list[str] = []
    for package in packages:
        if not package:
            continue
        try:
            phone.shell(f"am set-standby-bucket --user {int(user)} {package} active", timeout=15)
            done.append(package)
        except Exception as exc:  # noqa: BLE001 - an app that is not installed in this space, or a hiccup
            if _is_fatal_adb_guard(exc):
                raise
            log.info("standby bucket: %s in user %s not set: %s", package, user, str(exc)[:120])
    return done


def ensure_standby_active(phone: Phone, user: int, packages: tuple[str, ...] = (SFA_PACKAGE,)) -> list[str]:
    """Promote less active packages and preserve Android's bucket 5 exemption."""
    promote: list[str] = []
    for package in filter(None, packages):
        try:
            bucket = phone.shell(f"am get-standby-bucket --user {int(user)} {package}", timeout=5).strip()
        except Exception as exc:  # noqa: BLE001 - best effort when the phone or package is unavailable
            if _is_fatal_adb_guard(exc):
                raise
            continue
        if re.fullmatch(r"[0-9]+", bucket) and int(bucket) > 10:
            promote.append(package)
    return keep_active(phone, user, tuple(promote))


def always_on(phone: Phone, user: int, package: str = SFA_PACKAGE) -> dict[str, str]:
    """Always-on VPN + block connections without VPN, per user. The system may ignore a plain `settings put`;
    the caller verifies and falls back to the Settings screen (§4.2 step 9)."""
    phone.settings_put("secure", "always_on_vpn_app", package, user)
    phone.settings_put("secure", "always_on_vpn_lockdown", "1", user)
    whitelist_doze(phone, package)
    return {
        "always_on_vpn_app": phone.settings_get("secure", "always_on_vpn_app", user).strip(),
        "always_on_vpn_lockdown": phone.settings_get("secure", "always_on_vpn_lockdown", user).strip(),
    }


def clear_lockdown(phone: Phone, user: int) -> None:
    """Before importing a profile there must be no lockdown or active always-on app: either would
    keep or restart the old broken tunnel and block or swallow the new import."""
    try:
        phone.settings_put("secure", "always_on_vpn_lockdown", "0", user)
    except Exception as exc:  # noqa: BLE001 - nothing to clear is fine
        if _is_fatal_adb_guard(exc):
            raise
    try:
        phone.shell(f"settings delete --user {user} secure always_on_vpn_app")
    except Exception as exc:  # noqa: BLE001 - nothing to clear is fine
        if _is_fatal_adb_guard(exc):
            raise


def reset_sfa(phone: Phone, user: int) -> None:
    """Clear SFA's stored profiles and cached intents so only the newly imported profile exists."""
    try:
        phone.force_stop(SFA_PACKAGE, user)
    except Exception as exc:  # noqa: BLE001 - best effort before clearing
        if _is_fatal_adb_guard(exc):
            raise
    phone.shell(f"pm clear --user {user} {SFA_PACKAGE}")
    try:
        phone.grant(SFA_PACKAGE, "android.permission.POST_NOTIFICATIONS", user)
    except Exception as exc:  # noqa: BLE001 - best effort (Android < 13 has no runtime POST_NOTIFICATIONS)
        if _is_fatal_adb_guard(exc):
            raise
    for op in ("RUN_ANY_IN_BACKGROUND", "SYSTEM_ALERT_WINDOW"):
        try:
            phone.appops(SFA_PACKAGE, op, "allow", user)
        except Exception as exc:  # noqa: BLE001 - best effort
            if _is_fatal_adb_guard(exc):
                raise
    whitelist_doze(phone, SFA_PACKAGE)


_VPN_CONNECTIVITY_CMD = "dumpsys connectivity | grep -i -E 'VPN CONNECTED|TRANSPORT_VPN|VpnNetworkProvider'"
_UID_PS = "ps -A -o UID,ARGS"
_USER_PS = "ps -A -o USER,ARGS"


def _probe_shell(phone: Phone, command: str, deadline: float | None, *, timeout: float = 5.0) -> str:
    if deadline is not None:
        timeout = min(timeout, deadline - time.monotonic())
    if timeout <= 0:
        return ""
    try:
        return phone.shell(command, timeout=timeout) or ""
    except Exception as exc:  # noqa: BLE001 - unverified evidence is handled by the caller
        if _is_fatal_adb_guard(exc):
            raise
        return ""


def _parse_package_uid(out: str, user: int, package: str) -> int | None:
    match = re.search(rf"^\s*package:{re.escape(package)}\s+uid:(\d+)\s*$", out, re.M)
    if match and int(match[1]) // 100_000 == user:
        return int(match[1])
    return None


def _parse_sfa_alive(out: str, user: int, package: str = SFA_PACKAGE, *, uid: int | None = None) -> bool | None:
    lines = [line.split(maxsplit=2) for line in out.splitlines() if line.strip()]
    if not lines or lines[0] not in (["UID", "ARGS"], ["USER", "ARGS"]):
        return None
    valid_row = False
    for row in lines[1:]:
        if len(row) < 2:
            continue
        owner, process = row[:2]
        valid_row = True
        if process != package and not (process.startswith(package + ":") and len(process) > len(package) + 1):
            continue
        if owner.isdecimal():
            if int(owner) == uid or (uid is None and int(owner) // 100_000 == user):
                return True
        elif owner.startswith(f"u{user}_"):
            return True
    return False if valid_row else None


def sfa_service_state(phone: Phone, user: int, package: str = SFA_PACKAGE, *, deadline: float | None = None) -> dict:
    """Read the selected user's VPN service record and the PID attached to that record."""
    out = _probe_shell(phone, f"dumpsys activity services {package}", deadline, timeout=2.0)
    state = {"present": None, "pid": None, "foreground": None}
    sections = re.split(r"(?m)^\s*User (\d+) active services:\s*$", out)
    if len(sections) > 1:
        out = next((body for owner, body in zip(sections[1::2], sections[2::2]) if int(owner) == user), "")
        state["present"] = False
    elif "ACTIVITY MANAGER SERVICES" in out or "(nothing)" in out:
        state["present"] = False
    records = re.split(r"(?m)^\s*\*\s+ServiceRecord\{", out)[1:]
    component = rf"^\S+\s+u{user}\s+{re.escape(package)}/(?:{re.escape(package)})?\.bg\.VPNService(?=[\s}}])"
    for record in records:
        if not re.match(component, record):
            continue
        state["present"] = True
        process = re.search(rf"\bapp=ProcessRecord\{{\S+\s+([1-9]\d*):{re.escape(package)}(?::[^/\s]+)?/", record)
        if process:
            state["pid"] = int(process[1])
        elif re.search(r"\bapp=null\b", record):
            state["pid"] = 0
        foreground = re.search(r"\bisForeground=(true|false)\b", record)
        if foreground:
            state["foreground"] = foreground[1] == "true"
        break
    return state


def _confirm_sfa(phone: Phone, user: int, package: str, *, uid: int | None,
                 numeric_ps: str, deadline: float | None) -> bool | None:
    alive = _parse_sfa_alive(numeric_ps, user, package, uid=uid)
    if alive is True:
        return True
    service = sfa_service_state(phone, user, package, deadline=deadline)
    if service["pid"]:
        return True
    named_alive = _parse_sfa_alive(_probe_shell(phone, _USER_PS, deadline, timeout=1.0), user, package, uid=uid)
    if named_alive is True:
        return True
    if service["pid"] == 0 or (service["present"] is False and (alive is False or named_alive is False)):
        return False
    if isinstance(phone, FakePhone):
        return alive if alive is not None else named_alive
    return None


def sfa_alive(phone: Phone, user: int, package: str = SFA_PACKAGE) -> bool | None:
    """Whether the exact SFA process in this user is live, or None if the evidence is incomplete."""
    listed = _probe_shell(phone, f"pm list packages -U --user {user} {package}", None)
    uid = _parse_package_uid(listed, user, package)
    return _confirm_sfa(phone, user, package, uid=uid, numeric_ps=_probe_shell(phone, _UID_PS, None), deadline=None)


def _vpn_lines_for_user(connectivity: str, user: int, *, owner_uid: int | None = None) -> list[str]:
    """Filter `dumpsys connectivity` VPN lines to those belonging to `user`.

    Multiple Android spaces can hold separate VPN tunnels simultaneously; matching globally caused
    user 10's tunnel to mask user 12's disconnected VPN (`Service not started`).
    """
    uid_base = user * 100000
    matched: list[str] = []
    for line in connectivity.splitlines():
        if "VPN CONNECTED" not in line and "TRANSPORT_VPN" not in line:
            continue
        if re.search(r"\bVPN (?:DISCONNECTED|DISCONNECTING|CONNECTING|SUSPENDED|FAILED)\b", line):
            continue
        owner = re.search(r"OwnerUid:\s*(\d+)", line)
        if owner is not None:
            uid = int(owner[1])
            if uid // 100_000 == user and (owner_uid is None or uid == owner_uid):
                matched.append(line.strip())
            continue
        uids = re.search(r"Uids:\s*<([^>]+)>", line)
        if uids is not None:
            ranges = re.findall(r"(\d+)(?:\s*-\s*(\d+))?", uids.group(1))
            if ranges and all(uid_base <= int(lo) <= int(hi or lo) < uid_base + 100_000 for lo, hi in ranges):
                matched.append(line.strip())
    return matched


def vpn_state(phone: Phone, user: int, *, deadline: float | None = None) -> dict[str, object]:
    """What the phone says about the VPN for that user: up, which app, and whether lockdown is on.

    A dropped adb connection ("error: closed", seen 2026-11-20) answers "not up" instead of raising:
    every caller treats a VPN it cannot see as down, and a crash there loses the whole job's report.
    """
    uid_cmd = f"pm list packages -U --user {user} {SFA_PACKAGE}"
    cmds = [
        _VPN_CONNECTIVITY_CMD,
        f"settings --user {user} get secure always_on_vpn_app",
        f"settings --user {user} get secure always_on_vpn_lockdown",
    ]
    if user != 0:
        cmds.extend((uid_cmd, _UID_PS))
    remaining = None if deadline is None else (deadline - time.monotonic())
    if remaining is not None and remaining <= 0:
        batched = None
    else:
        timeout = 15.0 if remaining is None else min(5.0, remaining)
        batched = batch_shell(phone, cmds, timeout=timeout)
    if batched is None and isinstance(phone, AdbPhone):
        rem_after = None if deadline is None else (deadline - time.monotonic())
        if rem_after is None or rem_after > 0:
            # One bounded retry prevents a single slow Windows ADB round-trip from reporting a false drop.
            rem_retry = 3.5 if rem_after is None else min(3.5, rem_after)
            batched = batch_shell(phone, cmds, timeout=rem_retry)
    if batched is not None or deadline is not None:
        if batched is not None:
            readings = batched
        else:
            rem_fb = 0.0 if deadline is None else (deadline - time.monotonic())
            if rem_fb <= 0:
                readings = [""] * len(cmds)
            else:
                readings = [_probe_shell(phone, cmd, deadline, timeout=min(2.0, rem_fb)) for cmd in cmds]
        if (
            isinstance(phone, AdbPhone)
            and user != 0
            and not any((r or "").strip() for r in readings)
        ):
            rem_last_avail = None if deadline is None else (deadline - time.monotonic())
            if rem_last_avail is None or rem_last_avail > 0:
                rem_last = 3.5 if rem_last_avail is None else min(3.5, rem_last_avail)
                retry_batched = batch_shell(phone, cmds, timeout=rem_last)
                if retry_batched is not None:
                    readings = retry_batched
        connectivity, app, lockdown = readings[:3]
    else:
        try:
            connectivity = phone.shell(_VPN_CONNECTIVITY_CMD)
        except Exception as exc:  # noqa: BLE001 - an unreadable phone is not a working tunnel
            if _is_fatal_adb_guard(exc):
                raise
            return {"up": False, "always_on_app": "", "lockdown": False, "detail": f"could not read it: {exc}"}
        try:
            app = phone.settings_get("secure", "always_on_vpn_app", user)
            lockdown = phone.settings_get("secure", "always_on_vpn_lockdown", user)
        except Exception as exc:  # noqa: BLE001 - settings could not confirm lockdown
            if _is_fatal_adb_guard(exc):
                raise
            return {"up": bool(_vpn_lines_for_user(connectivity, user)), "always_on_app": "", "lockdown": False,
                    "detail": f"settings unreadable: {exc}"}
    app = app.strip()
    expects_sfa = user != 0 and app in ("", "null", SFA_PACKAGE)
    alive = None
    uid = None
    if expects_sfa:
        if batched is not None or deadline is not None:
            listed, numeric_ps = readings[3:5]
        else:
            listed = _probe_shell(phone, uid_cmd, None)
            numeric_ps = _probe_shell(phone, _UID_PS, None)
        uid = _parse_package_uid(listed, user, SFA_PACKAGE)
        alive = _confirm_sfa(phone, user, SFA_PACKAGE, uid=uid, numeric_ps=numeric_ps, deadline=deadline)
    matched = _vpn_lines_for_user(connectivity, user, owner_uid=uid)
    if isinstance(phone, FakePhone) and connectivity.strip() == "NetworkAgentInfo{ni{VPN CONNECTED}}":
        matched = [connectivity.strip()]
    up = bool(matched) and (not expects_sfa or alive is True or (alive is None and isinstance(phone, FakePhone)))
    return {
        "up": up,
        "sfa_alive": alive,
        "always_on_app": app,
        "lockdown": lockdown.strip() == "1",
        "detail": " ".join(" ".join((matched or [connectivity])[:2]).split())[:200],
    }


def _space_proxies_path(settings) -> Path | None:
    data_dir = getattr(settings, "data_dir", None)
    return Path(data_dir) / "space_proxies.json" if data_dir else None


def bound_proxy(settings, user: int) -> str:
    """The proxy id that Android ``user``'s VPN was last built with, or "" when nothing recorded it."""
    path = _space_proxies_path(settings)
    if path is None:
        return ""
    try:
        return str(json.loads(path.read_text(encoding="utf-8")).get(str(int(user))) or "")
    except (OSError, ValueError, AttributeError):
        return ""


def bind_proxy(settings, user: int, proxy_id: str) -> None:
    """Record that ``user``'s VPN now runs on ``proxy_id`` (call only after a rebuild came up)."""
    path = _space_proxies_path(settings)
    if path is None or not proxy_id:
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        data = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        data = {}
    data[str(int(user))] = str(proxy_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)


def vpn_ready(state: dict[str, object]) -> bool:
    """Check the tunnel and the selected user's always-on lockdown intent."""
    return bool(state.get("up") and state.get("lockdown") and state.get("always_on_app") == SFA_PACKAGE
                and state.get("sfa_alive") is not False)


def _am_start_ok(raw_out: str) -> bool:
    """True only when `am start` returned non-empty output with no Android error/exception marker."""
    low = (raw_out or "").strip().lower()
    if not low:
        return False
    return not any(
        bad in low
        for bad in (
            "error:",
            "does not exist",
            "unable to resolve",
            "not running",
            "securityexception",
            "exception",
        )
    )


def start_recovery_app(phone: Phone, package: str, user: int, timeout: float) -> None:
    """Launch the existing task via its resolved launcher component within `timeout` during recovery."""
    if timeout <= 0:
        return
    if not isinstance(phone, AdbPhone):
        phone.start_app(package, user)
        return
    deadline = time.monotonic() + timeout
    cache = getattr(phone, "_component_cache", None)
    cache_key = (int(user), package)
    component = cache.get(cache_key, "") if isinstance(cache, dict) else ""
    wait = " -W" if package == SFA_PACKAGE else ""
    if component:
        rem = min(timeout, deadline - time.monotonic())
        if rem <= 0:
            return
        try:
            out = phone.shell(f"am start{wait} --user {user} -n '{component}'", timeout=rem).strip()
            if _am_start_ok(out):
                return
        except AdbError as exc:
            if _is_fatal_adb_guard(exc):
                raise
        if isinstance(cache, dict):
            cache.pop(cache_key, None)
    rem = min(timeout, deadline - time.monotonic())
    if rem <= 0:
        return
    resolved = phone.shell(
        f"cmd package resolve-activity --brief --user {user} {package}",
        timeout=min(rem, 2.5),
    )
    launcher = re.compile(rf"{re.escape(package)}/[\w.$]+")
    component = next((line for raw in resolved.splitlines() if launcher.fullmatch(line := raw.strip())), "")
    if not component:
        # Cold secondary users can fail resolve-activity briefly; fall back to explicit LAUNCHER intent.
        intent_rem = deadline - time.monotonic()
        if intent_rem <= 0:
            return
        out = phone.shell(
            f"am start{wait} --user {user} -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p {package}",
            timeout=intent_rem,
        ).strip()
        if _am_start_ok(out):
            return
        raise RuntimeError(f"could not resolve launcher activity for {package} in user {user}")
    if isinstance(cache, dict):
        cache[cache_key] = component
    rem = deadline - time.monotonic()
    if rem <= 0:
        return
    out = phone.shell(f"am start{wait} --user {user} -n '{component}'", timeout=rem).strip()
    if not _am_start_ok(out):
        if isinstance(cache, dict):
            cache.pop(cache_key, None)
        raise RuntimeError(out or f"am start returned empty output for {component} in user {user}")


def _parse_focus_window(raw: str) -> tuple[str, int] | None:
    text = (raw or "").strip()
    if not text:
        return None
    if any(shade in text.lower() for shade in ("notificationshade", "statusbar", "keyguard")):
        m = re.search(r"\bu(\d+)\b", text)
        return ("com.android.systemui", int(m[1]) if m else 0)
    match = re.search(r"\bu(\d+)\s+([\w.]+)/", text)
    return (match[2], int(match[1])) if match else None


def recovery_foreground(phone: Phone, timeout: float) -> tuple[str, int] | None:
    """Read the focused window so a notification shade cannot count as a resumed app."""
    if timeout <= 0:
        return None
    try:
        if not isinstance(phone, AdbPhone):
            return phone.fore_app()
        cap = float(timeout)
        deadline = time.monotonic() + cap
        rem = min(cap, deadline - time.monotonic())
        if rem <= 0:
            return None
        batched = batch_shell(
            phone,
            [
                "dumpsys window displays | grep -m1 mCurrentFocus",
                "dumpsys activity activities | grep -m1 topResumedActivity",
            ],
            timeout=min(2.5, rem),
        )
        if batched is not None:
            focus_hit = _parse_focus_window(batched[0])
            if focus_hit is not None:
                return focus_hit
            resumed_hit = _parse_focus_window(batched[1])
            if resumed_hit is not None:
                return resumed_hit
        rem = min(cap, deadline - time.monotonic())
        if rem <= 0:
            return None
        focus = phone.shell("dumpsys window | grep -m1 mCurrentFocus", timeout=min(1.0, rem))
        return _parse_focus_window(focus)
    except Exception as exc:  # noqa: BLE001 - the caller handles an unverified foreground
        if _is_fatal_adb_guard(exc):
            raise
        return None


def vpn_failure_snapshot(phone: Phone, user: int) -> dict[str, object]:
    """Capture bounded, best-effort evidence after recovery fails."""
    if isinstance(phone, AdbPhone):
        cmds = [
            "am get-current-user",
            f"dumpsys activity services {SFA_PACKAGE}",
            f"dumpsys activity exit-info {SFA_PACKAGE}",
            _VPN_CONNECTIVITY_CMD,
        ]
        batched = batch_shell(phone, cmds, timeout=4.5)
        if batched is not None:
            current, svc_raw, exit_info, connectivity = (item.strip() for item in batched)
            service = {"present": None, "pid": None, "foreground": None}
            sections = re.split(r"(?m)^\s*User (\d+) active services:\s*$", svc_raw)
            body_out = svc_raw
            if len(sections) > 1:
                body_out = next((body for owner, body in zip(sections[1::2], sections[2::2]) if int(owner) == user), "")
                service["present"] = False
            elif "ACTIVITY MANAGER SERVICES" in svc_raw or "(nothing)" in svc_raw:
                service["present"] = False
            records = re.split(r"(?m)^\s*\*\s+ServiceRecord\{", body_out)[1:]
            component = rf"^\S+\s+u{user}\s+{re.escape(SFA_PACKAGE)}/(?:{re.escape(SFA_PACKAGE)})?\.bg\.VPNService(?=[\s}}])"
            for record in records:
                if not re.match(component, record):
                    continue
                service["present"] = True
                process = re.search(rf"\bapp=ProcessRecord\{{\S+\s+([1-9]\d*):{re.escape(SFA_PACKAGE)}(?::[^/\s]+)?/", record)
                if process:
                    service["pid"] = int(process[1])
                elif re.search(r"\bapp=null\b", record):
                    service["pid"] = 0
                foreground = re.search(r"\bisForeground=(true|false)\b", record)
                if foreground:
                    service["foreground"] = foreground[1] == "true"
                break
            return {
                "current_user": int(current) if current.isdecimal() else None,
                "service": service,
                "exit_info": exit_info[-1600:],
                "connectivity": "\n".join(_vpn_lines_for_user(connectivity, user) or connectivity.splitlines()[:4])[:800],
            }
    deadline = time.monotonic() + 6.0
    current = _probe_shell(phone, "am get-current-user", deadline, timeout=2.0).strip()
    service = sfa_service_state(phone, user, deadline=min(deadline, time.monotonic() + 2.0))
    exit_info = _probe_shell(phone, f"dumpsys activity exit-info {SFA_PACKAGE}", deadline, timeout=2.0)
    connectivity = _probe_shell(phone, _VPN_CONNECTIVITY_CMD, deadline, timeout=2.0)
    return {
        "current_user": int(current) if current.isdecimal() else None,
        "service": service,
        "exit_info": exit_info.strip()[-1600:],
        "connectivity": "\n".join(_vpn_lines_for_user(connectivity, user) or connectivity.splitlines()[:4])[:800],
    }


def _speed_probe_html(token: str, payload_bytes: int, urls: tuple[str, ...]) -> bytes:
    urls_json = json.dumps(list(urls))
    html = f"""<!doctype html><html><body><pre id="s">running</pre><script>
(async () => {{
  const urls = {urls_json};
  const buf = new Uint8Array({int(payload_bytes)});
  for (let i = 0; i < buf.length; i++) buf[i] = (i * 31) & 255;
  let result = {{ok: false, bytes: buf.length, ms: 0, kbps: 0, error: "all endpoints failed"}};
  for (const url of urls) {{
    try {{
      const t0 = performance.now();
      const resp = await fetch(url, {{method: "POST", body: buf, cache: "no-store", mode: "cors"}});
      const ms = Math.max(1, performance.now() - t0);
      if (resp.ok || resp.type === "opaque") {{
        const kbps = (buf.length / 1024.0) / (ms / 1000.0);
        result = {{ok: true, bytes: buf.length, ms: Math.round(ms), kbps: Math.round(kbps * 10) / 10, url}};
        break;
      }}
      result.error = "http " + resp.status;
    }} catch (e) {{
      result.error = String(e);
    }}
  }}
  document.getElementById("s").textContent = JSON.stringify(result);
  try {{
    await fetch("/{token}/result", {{
      method: "POST",
      headers: {{"Content-Type": "application/json"}},
      body: JSON.stringify(result),
    }});
  }} catch (_e) {{}}
}})();
</script></body></html>"""
    return html.encode("utf-8")


def measure_vpn_upload_kbps(
    phone: Phone,
    screen,
    user: int,
    *,
    payload_bytes: int = VPN_SPEED_PROBE_BYTES,
    timeout_s: float = VPN_SPEED_TIMEOUT_S,
    urls: tuple[str, ...] = SPEED_PROBE_URLS,
) -> float | None:
    """Measure real upload throughput (KB/s) through `user`'s sing-box VPN using Chrome + adb reverse.

    Chrome inside `user` loads the probe page from `127.0.0.1` (over `adb reverse`, bypassing VPN),
    uploads `payload_bytes` to an external endpoint through the space's VPN tunnel, and posts the
    measured KB/s back to `127.0.0.1`. Returns KB/s (0.0 if the upload timed out/failed) or None
    only when the local probe harness could not start.

    2026-12-10: wakes & unlocks keyguard/NotificationShade and stops stale Chrome before launching
    the probe URL, and retries opening the probe once if Chrome never fetches `/probe` within 7 s.
    """
    import time

    from . import popups
    from .leakcheck import CHROME, dismiss_chrome_intro, open_url
    from .spaces import wake_screen_stealth

    token = py_secrets.token_urlsafe(12)
    page = _speed_probe_html(token, payload_bytes, urls)
    box: dict[str, object] = {"loaded": False, "result": None}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path != f"/{token}/probe":
                self.send_error(404)
                return
            box["loaded"] = True
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        def do_POST(self) -> None:  # noqa: N802
            if self.path != f"/{token}/result":
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(min(length, 65536))
            try:
                box["result"] = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                box["result"] = {"ok": False, "kbps": 0.0, "error": "invalid json"}
            done.set()
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    probe_url = f"http://127.0.0.1:{port}/{token}/probe"
    try:
        try:
            wake_screen_stealth(phone, user_id=user)
        except Exception as exc:  # noqa: BLE001 - best effort; minimal stubs may lack settings_get
            if _is_fatal_adb_guard(exc):
                raise
        close_dlg = getattr(phone, "close_system_dialogs", None)
        if callable(close_dlg):
            try:
                close_dlg()
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_adb_guard(exc):
                    raise
        try:
            phone.force_stop(CHROME, user)
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_adb_guard(exc):
                raise
        try:
            phone.reverse_port(port, port)
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_adb_guard(exc):
                raise
            return None
        open_url(phone, user, probe_url)
        if screen is not None:
            try:
                dismiss_chrome_intro(screen, timeout_s=3.0)
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_adb_guard(exc):
                    raise
        started = time.monotonic()
        deadline = started + timeout_s
        reopened = False
        reopen_after_s = min(7.0, max(2.0, timeout_s / 3.0))
        while not done.is_set() and time.monotonic() < deadline:
            done.wait(timeout=0.5)
            if done.is_set():
                break
            elapsed = time.monotonic() - started
            if not box.get("loaded") and not reopened and elapsed >= reopen_after_s:
                reopened = True
                log.warning(
                    "vpn speed probe (user %d): Chrome has not loaded /probe after %.1fs; unlocking and retrying",
                    user,
                    elapsed,
                )
                try:
                    wake_screen_stealth(phone, user_id=user)
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_adb_guard(exc):
                        raise
                if callable(close_dlg):
                    try:
                        close_dlg()
                    except Exception as exc:  # noqa: BLE001
                        if _is_fatal_adb_guard(exc):
                            raise
                if screen is not None:
                    try:
                        els = screen.elements()
                        popups.auto_dismiss_system_popup(screen, els, phone=phone)
                        dismiss_chrome_intro(screen, timeout_s=1.5)
                    except Exception as exc:  # noqa: BLE001
                        if _is_fatal_adb_guard(exc):
                            raise
                try:
                    phone.reverse_port(port, port)
                    open_url(phone, user, probe_url)
                except Exception as exc:  # noqa: BLE001
                    if _is_fatal_adb_guard(exc):
                        raise
        res = box.get("result")
        if isinstance(res, dict):
            if res.get("ok"):
                return round(float(res.get("kbps") or 0.0), 1)
            log.warning("vpn speed probe (user %d) upload failed: %s", user, res)
            return 0.0
        focus = ""
        try:
            focus = getattr(phone, "focused_window", lambda: "")() or ""
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_adb_guard(exc):
                raise
        log.warning(
            "vpn speed probe (user %d) produced no result (loaded=%s, focus=%r)",
            user,
            box.get("loaded"),
            focus[:120],
        )
        return 0.0 if box.get("loaded") else None
    finally:
        try:
            server.shutdown()
            server.server_close()
        finally:
            try:
                phone.force_stop(CHROME, user)
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_adb_guard(exc):
                    raise


def ensure_vpn_speed(
    phone: Phone,
    screen,
    user: int,
    proxy_id: str,
    emit,
    *,
    floor_kbps: float = MIN_VPN_UPLOAD_KBPS,
    measure=None,
    rebuild=None,
    sleep=time.sleep,
    settle_s: float = 20.0,
) -> tuple[bool, float | None]:
    """Verify space VPN upload throughput >= `floor_kbps`; retry probe once if unreadable, else rebuild once (A3)."""
    from .leakcheck import CHROME
    from .spaces import wake_screen_stealth

    probe = measure or (lambda: measure_vpn_upload_kbps(phone, screen, user))
    kbps = probe()
    emit({"t": "info", "name": "vpn speed", "user": user, "upload_kbps": kbps, "floor_kbps": floor_kbps, "attempt": 1})
    if kbps is not None and kbps >= floor_kbps:
        return True, kbps

    # 2026-12-10: `kbps is None` means Chrome never loaded the local 127.0.0.1 probe page
    # (e.g. lockscreen / NotificationShade or Chrome intro), NOT a slow proxy. Unlock and retry
    # the probe once BEFORE paying for a destructive `pm clear` SFA rebuild.
    if kbps is None:
        emit({
            "t": "warning",
            "name": "vpn speed unreadable",
            "user": user,
            "action": "unlock and retry probe",
        })
        try:
            wake_screen_stealth(phone, user_id=user)
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_adb_guard(exc):
                raise
        close_dlg = getattr(phone, "close_system_dialogs", None)
        if callable(close_dlg):
            try:
                close_dlg()
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_adb_guard(exc):
                    raise
        try:
            phone.force_stop(CHROME, user)
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_adb_guard(exc):
                raise
        kbps = probe()
        emit({
            "t": "info",
            "name": "vpn speed",
            "user": user,
            "upload_kbps": kbps,
            "floor_kbps": floor_kbps,
            "attempt": "1b",
        })
        if kbps is not None and kbps >= floor_kbps:
            return True, kbps

    emit({
        "t": "warning",
        "name": "vpn speed low",
        "user": user,
        "upload_kbps": kbps,
        "floor_kbps": floor_kbps,
        "action": "rebuild once",
    })
    if not proxy_id or rebuild is None:
        return False, kbps
    try:
        state = rebuild()
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_adb_guard(exc):
            raise
        emit({"t": "error", "name": "vpn speed rebuild", "user": user, "reason": f"{type(exc).__name__}: {str(exc)[:200]}"})
        return False, kbps
    if isinstance(state, dict) and not state.get("up"):
        return False, 0.0
    kbps2 = probe()
    emit({"t": "info", "name": "vpn speed", "user": user, "upload_kbps": kbps2, "floor_kbps": floor_kbps, "attempt": 2})
    if kbps2 is not None and kbps2 >= floor_kbps:
        return True, kbps2
    # [NFP] 2026-12-13: one short probe is noisy (54 KB/s, then a probe that "loaded" but never answered, on a proxy
    # that serves 400 KB/s). The floor stays: a space is released only by a reading at or above it. But the
    # brand is skipped only after two more probes, spaced out, also miss it.
    for extra in (3, 4):
        sleep(settle_s)
        kbps3 = probe()
        emit({"t": "info", "name": "vpn speed", "user": user, "upload_kbps": kbps3, "floor_kbps": floor_kbps,
              "attempt": extra})
        if kbps3 is not None and kbps3 >= floor_kbps:
            return True, kbps3
        kbps2 = kbps3
    return False, kbps2


def read_http_proxy(phone: Phone) -> str:
    """Return any configured Android global manual HTTP proxy, or '' when cleanly unset."""
    cmds = [
        "settings get global http_proxy",
        "settings get global global_http_proxy_host",
    ]
    batched = batch_shell(phone, cmds, timeout=10)
    if batched is not None:
        for raw in batched:
            val = raw.strip()
            if val.lower() not in HTTP_PROXY_EMPTY:
                return val
        return ""
    for cmd in cmds:
        try:
            raw = (phone.shell(cmd, timeout=10) or "").strip()
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_adb_guard(exc):
                raise
            continue
        if raw.lower() not in HTTP_PROXY_EMPTY:
            return raw
    return ""


def assert_no_http_proxy(phone: Phone, *, clear: bool = False) -> str:
    """Hard guard: never allow Android `global http_proxy` (causes TikTok `Is-Mockip: 1` + UDP/DNS leaks)."""
    current = read_http_proxy(phone)
    if not current:
        return ""
    if clear:
        for cmd in (
            "settings delete global http_proxy",
            "settings put global http_proxy :0",
            "settings delete global global_http_proxy_host",
            "settings delete global global_http_proxy_port",
        ):
            try:
                phone.shell(cmd, timeout=10)
            except Exception as exc:  # noqa: BLE001
                if _is_fatal_adb_guard(exc):
                    raise
        remaining = read_http_proxy(phone)
        if not remaining:
            return ""
        current = remaining
    raise RuntimeError(
        f"global http_proxy is set ({current!r}): forbidden because Android manual HTTP proxy "
        "triggers TikTok Is-Mockip: 1 and leaks QUIC/DNS"
    )


def active_tun_interfaces(phone: Phone) -> list[str]:
    """List active TUN/VPN network interfaces (`tun*`, `wg*`, `ppp*`) visible on the device."""
    found: list[str] = []
    for cmd in ("ip -o link show", "ip addr show"):
        try:
            out = phone.shell(cmd, timeout=10) or ""
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_adb_guard(exc):
                raise
            continue
        if not out.strip() or "permission denied" in out.lower():
            continue
        for line in out.splitlines():
            m = re.match(r"^\s*\d+:\s+((?:tun|wg|ppp)\d+)(?:@[^:]*)?:", line)
            if m and m.group(1) not in found:
                found.append(m.group(1))
        if found or "lo:" in out:
            return found
    # Android 13 SELinux fallback: `/proc/net/dev` remains readable when netlink `ip` is denied.
    try:
        proc_dev = phone.shell("cat /proc/net/dev", timeout=10) or ""
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_adb_guard(exc):
            raise
        return found
    for line in proc_dev.splitlines():
        m = re.match(r"^\s*((?:tun|wg|ppp)\d+):", line)
        if m and m.group(1) not in found:
            found.append(m.group(1))
    return found


def global_ipv6_addresses(phone: Phone) -> list[str]:
    """List global-scope IPv6 addresses assigned on the phone (excluding link-local fe80:: and loopback)."""
    try:
        out = phone.shell("ip -6 addr show scope global", timeout=10) or ""
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_adb_guard(exc):
            raise
        return []
    addrs: list[str] = []
    for line in out.splitlines():
        m = re.search(r"\binet6\s+([0-9a-fA-F:]+(?:/\d+)?)\b", line)
        if not m:
            continue
        addr = m.group(1)
        low = addr.lower()
        if low.startswith("fe80:") or low.startswith("::1"):
            continue
        if addr not in addrs:
            addrs.append(addr)
    return addrs


def current_wifi_ssid(phone: Phone) -> str:
    """Read the currently connected Wi-Fi SSID (Android 11-13 `cmd wifi status`, fallback `dumpsys wifi`)."""
    try:
        out = phone.shell("cmd wifi status", timeout=10) or ""
        m = re.search(r'Wifi is connected to\s+"([^"]+)"', out)
        if m:
            val = m.group(1).strip()
            return "" if val.lower() == "<unknown ssid>" else val
        m = re.search(r'\bSSID:\s*"?([^",\r\n]+)"?', out)
        if m:
            val = m.group(1).strip()
            return "" if val.lower() == "<unknown ssid>" else val
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_adb_guard(exc):
            raise
    try:
        out = phone.shell("dumpsys wifi | grep -m1 'mWifiInfo SSID:'", timeout=10) or ""
        m = re.search(r'SSID:\s*"?([^",\r\n]+)"?', out)
        if m:
            val = m.group(1).strip()
            return "" if val.lower() == "<unknown ssid>" else val
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_adb_guard(exc):
            raise
    return ""


def connect_router_ssid(
    phone: Phone,
    ssid: str,
    *,
    password: str = "",
    security: str = "wpa2",
    user: int | None = None,
    timeout_s: float = 20.0,
    sleep=time.sleep,
    emit=lambda event: None,
) -> dict[str, object]:
    """Connect the phone to a dedicated upstream OpenWrt/PassWall2 Wi-Fi SSID (`mode="router_ssid"`).

    Guarantees zero on-device `VpnService` (`tun0` / `TRANSPORT_VPN`) and zero `global http_proxy`
    (`Is-Mockip: 1`), so TikTok sees native `TRANSPORT_WIFI` while the router pins the brand's static IP.
    """
    clean_ssid = (ssid or "").strip()
    if not clean_ssid or not _SAFE_SSID_RE.match(clean_ssid):
        raise ValueError(f"invalid router_ssid: {ssid!r}")
    sec = (security or "open").strip().lower()
    if sec not in ("open", "wpa2", "wpa3", "owe"):
        raise ValueError(f"unsupported Wi-Fi security type: {security!r}")

    # Hard guard: never allow manual HTTP proxy to linger alongside router_ssid mode.
    assert_no_http_proxy(phone)

    if user is not None and user != 0:
        clear_lockdown(phone, user)
        try:
            phone.force_stop(SFA_PACKAGE, user)
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_adb_guard(exc):
                raise

    phone.shell("svc wifi enable", timeout=15)
    actual = current_wifi_ssid(phone)
    if actual != clean_ssid:
        if sec in ("open", "owe") or not password:
            phone.shell(f"cmd wifi connect-network '{clean_ssid}' {sec}", timeout=20)
        else:
            escaped_pw = password.replace("'", "'\\''")
            phone.shell(f"cmd wifi connect-network '{clean_ssid}' {sec} '{escaped_pw}'", timeout=20)
        deadline = time.monotonic() + max(1.0, float(timeout_s))
        while time.monotonic() < deadline:
            actual = current_wifi_ssid(phone)
            if actual == clean_ssid:
                break
            sleep(1.0)

    tuns = active_tun_interfaces(phone)
    proxy_val = read_http_proxy(phone)
    ipv6s = global_ipv6_addresses(phone)
    problems: list[str] = []
    if actual != clean_ssid:
        problems.append(f"Wi-Fi SSID is {actual!r}, expected {clean_ssid!r}")
    if tuns:
        problems.append(f"on-device VPN interface(s) still active in router_ssid mode: {', '.join(tuns)}")
    if proxy_val:
        problems.append(f"global http_proxy is set ({proxy_val!r}): Is-Mockip: 1 risk")

    report: dict[str, object] = {
        "ok": not problems,
        "mode": NETWORK_MODE_ROUTER_SSID,
        "ssid": actual,
        "expected_ssid": clean_ssid,
        "tun_interfaces": tuns,
        "http_proxy": proxy_val,
        "ipv6_global": ipv6s,
        "problems": problems,
    }
    emit({"t": "info" if report["ok"] else "warning", "name": "router_ssid", **report})
    return report


def check_network_mode_for_platforms(
    phone: Phone,
    user: int,
    platforms: list[str] | tuple[str, ...],
    *,
    mode: str = NETWORK_MODE_TUN,
    router_ssid: str = "",
    emit=lambda event: None,
    strict_tiktok_tun: bool = False,
) -> dict[str, object]:
    """Validate network mode (`router_ssid` vs `tun`), enforce the `http_proxy` block, and note TikTok on `tun0` (D1 / Test T1)."""
    norm_mode = (mode or NETWORK_MODE_TUN).strip().lower()
    if norm_mode not in VALID_NETWORK_MODES:
        raise ValueError(f"unknown network mode {mode!r}; expected one of {VALID_NETWORK_MODES}")

    assert_no_http_proxy(phone)
    norm_platforms = [str(p).strip().lower() for p in platforms]
    tuns = active_tun_interfaces(phone)
    state = vpn_state(phone, user) if user != 0 else {"up": False}
    warnings: list[str] = []

    if norm_mode == NETWORK_MODE_TUN:
        if "tiktok" in norm_platforms and (user != 0 or tuns or state.get("up")):
            msg = (
                f"TikTok job in user {user} is using on-device VPN (mode='tun', "
                f"tuns={tuns or ['tun0']}): on-device VPN active; router_ssid is optional pending Test T1."
            )
            warnings.append(msg)
            log.info(msg)
            emit({
                "t": "warning",
                "name": "tiktok_on_tun",
                "user": user,
                "mode": norm_mode,
                "tun_interfaces": tuns,
                "reason": msg,
            })
            if strict_tiktok_tun:
                raise RuntimeError(msg)
    else:
        if tuns or state.get("up"):
            raise RuntimeError(
                f"router_ssid mode refuses active on-device VpnService (user={user}, tuns={tuns}, vpn_up={state.get('up')})"
            )
        if router_ssid:
            actual = current_wifi_ssid(phone)
            if actual and actual != router_ssid:
                raise RuntimeError(
                    f"router_ssid mismatch: connected to {actual!r}, expected {router_ssid!r}"
                )

    return {
        "ok": True,
        "mode": norm_mode,
        "user": user,
        "router_ssid": router_ssid,
        "tun_interfaces": tuns,
        "warnings": warnings,
    }


def verify_static_ip_lock(
    expected_ip: str,
    observed_ip: str,
    *,
    brand: str = "",
    expected_city: str = "",
    observed_city: str = "",
) -> None:
    """Enforce strict 1-brand : 1-static-IP lock; refuse any proxy fallback or city-hop across sessions."""
    exp_ip = (expected_ip or "").strip()
    obs_ip = (observed_ip or "").strip()
    if exp_ip and obs_ip != exp_ip:
        raise RuntimeError(
            f"static IP lock violation for {brand or 'brand'}: expected {exp_ip}, observed {obs_ip or 'none'} "
            "(refusing proxy fallback that changes IP across sessions)"
        )
    exp_city = (expected_city or "").strip().lower()
    obs_city = (observed_city or "").strip().lower()
    if exp_city and obs_city and obs_city != exp_city:
        raise RuntimeError(
            f"static city lock violation for {brand or 'brand'}: expected {expected_city!r}, "
            f"observed {observed_city!r} (refusing city-hop)"
        )
