"""The leak check before every sitting (PLAN §4.5).

US space: the VPN must be up and locked, and the exit address must be the proxy's, in the US. G2G: no VPN at
all, and an Indonesian address. Both: no SIM, the right time zone, location off.

The IP is read inside the space, because the laptop's own adb commands do not use the phone's VPN: Chrome opens
`https://1.1.1.1/cdn-cgi/trace`, which prints `ip=` and `loc=` as plain text.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from .adb import Phone
from .ui import Element, Screen, Signature, find, wait_for
from .vpn import vpn_state

CHROME = "com.android.chrome"
TRACE_URL = "https://1.1.1.1/cdn-cgi/trace"
DNS_URL = "https://browserleaks.com/dns"
WEBRTC_URL = "https://browserleaks.com/webrtc"

CHROME_FIRST_RUN = Signature(
    "chrome first run",
    any_of=(
        "Accept & continue",
        "Use without an account",
        "No thanks",
        "Welcome to Chrome",
        "Make Chrome your own",
        "Stay signed out",
        "Chrome notifications",
    ),
)
CHROME_INTRO_LABELS = ("Stay signed out", "Accept & continue", "Use without an account", "No thanks", "Got it", "Not now")


@dataclass
class LeakResult:
    ok: bool
    ip: str | None = None
    loc: str | None = None
    problems: list[str] = field(default_factory=list)
    detail: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {"ok": self.ok, "ip": self.ip, "loc": self.loc, "problems": self.problems, "detail": self.detail}


def open_url(phone: Phone, user: int, url: str) -> None:
    phone.shell(f'am start --user {user} -a android.intent.action.VIEW -d "{url}" -p {CHROME}', timeout=30)


def page_text(screen: Screen) -> str:
    return "\n".join(f"{e.text}\n{e.desc}" for e in screen.elements() if e.text or e.desc)


def _dismiss_chrome_prompt(screen: Screen, elements: list[Element]) -> bool:
    if not CHROME_FIRST_RUN.matches(elements):
        return False
    for label in CHROME_INTRO_LABELS:
        button = find(elements, label)
        if button is not None:
            screen.tap(button)
            time.sleep(0.25)
            return True
    return False


def dismiss_chrome_intro(screen: Screen, timeout_s: float = 6.0) -> int:
    """Chrome's first-run screens (§4.2 step 11): up to three taps. Returns how many were dismissed.

    Exits immediately when Chrome is already past first-run (non-empty non-intro UI) instead of
    burning the full `timeout_s` waiting for a dialog that is not there.
    """
    from . import ui as ui_mod

    dismissed = 0
    for _ in range(3):
        deadline = ui_mod.time.monotonic() + timeout_s
        delay = 0.12
        elements: list[Element] = []
        matched = False
        while True:
            try:
                elements = screen.elements()
            except Exception:  # noqa: BLE001
                return dismissed
            if CHROME_FIRST_RUN.matches(elements):
                matched = True
                break
            if elements:
                return dismissed
            if ui_mod.time.monotonic() >= deadline:
                return dismissed
            ui_mod.time.sleep(delay)
            delay = min(0.5, delay * 1.7)
        if matched and _dismiss_chrome_prompt(screen, elements):
            dismissed += 1
        else:
            return dismissed
    return dismissed


def trace_url(now: float | None = None) -> str:
    """The trace page with a cache-busting query: Chrome must fetch it, never show its cached copy.

    Found the hard way on 2026-11-20: with the space's DNS broken, Chrome kept showing the trace page
    it had loaded minutes earlier, so the check read a fresh-looking `ip=`/`loc=` from a dead network.
    A unique query forces a real request, and `read_trace` also checks the page's own `ts=`.
    """
    return f"{TRACE_URL}?t={int(now if now is not None else time.time())}"


def _parse_trace(text: str, max_age_s: float = 600.0) -> tuple[str | None, str | None]:
    """Extract (ip, loc) from trace text, rejecting stale cached pages by `ts=`."""
    ip = re.search(r"\bip=([0-9a-fA-F:.]+)", text, re.IGNORECASE)
    # OCR reads "loc=ID" as "loc=1D" (2026-12-02): map look-alike digits back to letters.
    loc_raw = re.search(r"\bloc=([A-Z0-9]{2})\b", text)
    loc = None
    if loc_raw is not None:
        fixed = loc_raw.group(1).translate(str.maketrans("10582", "IOSBZ"))
        loc = re.match(r"([A-Z]{2})$", fixed)
    stamp = re.search(r"\bts=(\d+)", text, re.IGNORECASE)
    fresh = True
    if stamp is not None:
        fresh = abs(time.time() - float(stamp.group(1))) <= max_age_s
    if ip and loc and fresh:
        return ip.group(1), loc.group(1)
    return None, None


def _ocr_trace_text(screen: Screen) -> str:
    """Read Chrome's rendered trace page via Windows OCR when Chrome 158 hides <pre> from uiautomator2."""
    if os.name != "nt" or not hasattr(screen, "screenshot"):
        return ""
    with tempfile.TemporaryDirectory() as tmp:
        raw_path = Path(tmp) / "trace.png"
        ocr_path = Path(tmp) / "trace_ocr.png"
        screen.screenshot(raw_path)
        if not raw_path.exists():
            return ""
        target = raw_path
        try:
            from PIL import Image

            with Image.open(raw_path) as img:
                crop_h = max(1, min(img.height, img.height // 2))
                cropped = img.crop((0, min(200, crop_h // 2), img.width, crop_h))
                upscaled = cropped.resize((cropped.width * 3, cropped.height * 3), Image.Resampling.BICUBIC)
                upscaled.save(ocr_path)
                target = ocr_path
        except Exception:  # noqa: BLE001 - fall back to uncropped image if PIL fails
            pass

        ps_script = (
            "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
            "$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]; "
            "$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]; "
            "$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]; "
            "$asTask=([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { "
            "$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and "
            "$_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]; "
            "function Await($t,$r){ $n=$asTask.MakeGenericMethod($r).Invoke($null,@($t)); $n.Wait(-1)|Out-Null; $n.Result }; "
            # A plain .NET stream, not StorageFile: StorageFile answered "Access is denied ... not in a
            # location that the application has access to" from a process with a package identity
            # (2026-12-02), so G2G's trace page could never be read.
            "$null=[Windows.Storage.Streams.IRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]; "
            f"$fs=[System.IO.File]::OpenRead('{target}'); "
            "$s=[System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fs); "
            "$d=Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)) ([Windows.Graphics.Imaging.BitmapDecoder]); "
            "$b=Await ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap]); "
            "$e=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages(); "
            "$r=Await ($e.RecognizeAsync($b)) ([Windows.Media.Ocr.OcrResult]); "
            "Write-Output $r.Text"
        )
        try:
            done = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_script],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
            )
            return done.stdout.strip() if done.returncode == 0 else ""
        except Exception:  # noqa: BLE001
            return ""


def read_trace(
    phone: Phone, screen: Screen, user: int, timeout_s: float = 30.0, max_age_s: float = 600.0
) -> tuple[str | None, str | None, str]:
    """Open the Cloudflare trace page and read `ip=` and `loc=` *from a page fetched just now*.

    A page older than ``max_age_s`` (its own `ts=`) is not an answer: the network may be down and
    the browser showing a cached copy. Returns (None, None, text) in that case, so the check fails.
    """
    if hasattr(phone, "focused_window"):
        from .spaces import wake_screen_stealth

        try:
            wake_screen_stealth(phone, user_id=user)
        except Exception:  # noqa: BLE001
            pass
    close_dlg = getattr(phone, "close_system_dialogs", None)
    if callable(close_dlg):
        try:
            close_dlg()
        except Exception:  # noqa: BLE001
            pass
    open_url(phone, user, trace_url())
    dismiss_chrome_intro(screen)
    deadline = time.monotonic() + timeout_s
    deadline_text = ""
    attempt = 0
    while True:
        elements = screen.elements()
        if _dismiss_chrome_prompt(screen, elements):
            attempt += 1
            if time.monotonic() >= deadline or attempt >= max(1, int(timeout_s)):
                break
            continue
        deadline_text = "\n".join(f"{e.text}\n{e.desc}" for e in elements if e.text or e.desc)
        ip, loc = _parse_trace(deadline_text, max_age_s=max_age_s)
        if ip and loc:
            return ip, loc, deadline_text
        if hasattr(screen, "screenshot") and ("1.1.1.1" in deadline_text or attempt >= 3):
            ocr_text = _ocr_trace_text(screen)
            if ocr_text:
                ip, loc = _parse_trace(ocr_text, max_age_s=max_age_s)
                if ip and loc:
                    return ip, loc, ocr_text
                deadline_text = ocr_text
        attempt += 1
        if time.monotonic() >= deadline or attempt >= max(1, int(timeout_s)):
            break
        time.sleep(1.0)
    return None, None, deadline_text


def check_us(
    phone: Phone,
    screen: Screen,
    user: int,
    expected_ip: str | None = None,
    expected_zone: str = "America/New_York",
    shots_dir: Path | None = None,
) -> LeakResult:
    result = LeakResult(ok=False)
    state = vpn_state(phone, user)
    result.detail["vpn"] = state
    if not state["up"]:
        result.problems.append("the VPN is not up")
    if not state["lockdown"]:
        result.problems.append("lockdown is off (a dead proxy would leak the home IP)")
    if state["always_on_app"] not in ("", "null", "io.nekohasekai.sfa"):
        result.problems.append(f"always-on VPN is another app: {state['always_on_app']}")

    ip, loc, raw = read_trace(phone, screen, user)
    result.ip, result.loc = ip, loc
    if ip is None or loc is None:
        result.problems.append("could not read the trace page")
        if shots_dir:
            screen.screenshot(shots_dir / "leakcheck-trace.png")
    else:
        if loc != "US":
            result.problems.append(f"the exit is {loc}, not US")
        if expected_ip and ip != expected_ip:
            result.problems.append(f"the exit IP changed: {ip} (expected {expected_ip})")

    zone = phone.timezone()
    result.detail["timezone"] = zone
    if zone != expected_zone:
        result.problems.append(f"time zone is {zone}, not {expected_zone}")
    sim = phone.prop("gsm.sim.state")
    result.detail["sim"] = sim
    if "ABSENT" not in sim:
        result.problems.append(f"a SIM is present: {sim}")
    location = phone.settings_get("secure", "location_mode", user).strip()
    result.detail["location_mode"] = location
    if location not in ("0", "null", ""):
        result.problems.append(f"location is on (mode {location})")

    result.ok = not result.problems
    return result


def check_g2g(phone: Phone, screen: Screen, shots_dir: Path | None = None) -> LeakResult:
    """G2G: no VPN anywhere in the owner user, an Indonesian exit, Jakarta time, no SIM."""
    result = LeakResult(ok=False)
    # Only user 0's own tunnel counts. The old check grepped all of `dumpsys connectivity` for "vpn",
    # which always matches the "VpnNetworkProvider:0" entry and every space's tunnel (2026-12-02).
    vpn = vpn_state(phone, 0)
    result.detail["vpn"] = str(vpn.get("detail") or "")[:200]
    if vpn.get("up"):
        result.problems.append("a VPN is up in the owner user")
    if str(vpn.get("always_on_app") or "").strip().lower() not in ("", "null"):   # unset reads "null"
        result.problems.append(f"the owner user has an always-on VPN app: {vpn['always_on_app']}")

    ip, loc, _ = read_trace(phone, screen, 0)
    result.ip, result.loc = ip, loc
    if loc is None:
        result.problems.append("could not read the trace page")
        if shots_dir:
            screen.screenshot(shots_dir / "leakcheck-g2g.png")
    elif loc != "ID":
        result.problems.append(f"the exit is {loc}, not ID")

    zone = phone.timezone()
    result.detail["timezone"] = zone
    if zone != "Asia/Jakarta":
        result.problems.append(f"time zone is {zone}, not Asia/Jakarta")
    sim = phone.prop("gsm.sim.state")
    result.detail["sim"] = sim
    if "ABSENT" not in sim:
        result.problems.append(f"a SIM is present: {sim}")

    result.ok = not result.problems
    return result


def deep_checks(phone: Phone, screen: Screen, user: int, shots_dir: Path | None = None) -> dict[str, str]:
    """DNS and WebRTC pages, kept as text + screenshots for a human look (§4.5 steps 3-4, once a day)."""
    out: dict[str, str] = {}
    for name, url in (("dns", DNS_URL), ("webrtc", WEBRTC_URL)):
        open_url(phone, user, url)
        time.sleep(8)
        out[name] = page_text(screen)[:4000]
        if shots_dir:
            screen.screenshot(shots_dir / f"leakcheck-{name}.png")
    return out
