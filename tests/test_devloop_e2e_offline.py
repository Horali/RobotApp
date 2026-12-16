"""Offline end-to-end test: alias creation -> real worker.js -> TikTok signup -> mail_reader -> expiry.

No real phone, no internet: the real Worker script runs in a local Node subprocess,
a fake Chameleon HTTP server stands in for the daemon, and the phone/screen are scripted.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from robotapp.devloop_alias import create_and_link_alias
from robotapp.fake import FakePhone, fake_account_guard
from robotapp.login.devloop import DevloopCodeReader
from robotapp.login.tiktok import TIKTOK as TIKTOK_PKG
from robotapp.login.tiktok import TikTokLogin
from robotapp.log import Secret
from robotapp.registry import Registry
from robotapp.secrets import Chameleon
from robotapp.ui import Element, load_xml_fixture

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "accounts"
REPO_ROOT = Path(__file__).resolve().parents[1]
PROJECTS = REPO_ROOT.parent
_WORKTREE_SUFFIX = "-devloop-codes" if REPO_ROOT.name.endswith("-devloop-codes") else ""


def _resolve_sibling(repo_name: str, rel: str, *, required_marker: str = "") -> Path:
    candidates: list[Path] = []
    if _WORKTREE_SUFFIX:
        candidates.append(PROJECTS / f"{repo_name}{_WORKTREE_SUFFIX}" / rel)
    candidates.append(PROJECTS / repo_name / rel)
    devloop_wt = PROJECTS / f"{repo_name}-devloop-codes" / rel
    if devloop_wt not in candidates:
        candidates.append(devloop_wt)
    if required_marker:
        for path in candidates:
            if path.is_file():
                try:
                    if required_marker in path.read_text(encoding="utf-8", errors="ignore"):
                        return path
                except OSError:
                    pass
    for path in candidates:
        if path.is_file():
            return path
    return candidates[0]


WORKER_JS = _resolve_sibling("Devloop", "src/worker.js", required_marker="CODES_KV")
MAIL_READER_PY = _resolve_sibling("ClipMaker", "email_flow/mail_reader.py", required_marker="DevloopCodeReader")

TOKEN = "e2e-devloop-token"
FORWARD_TO = "copy@gmail.test"


def el(
    text: str = "",
    *,
    desc: str = "",
    rid: str = "",
    bounds: tuple[int, int, int, int] = (48, 400, 980, 520),
    enabled: bool = True,
    clickable: bool = False,
) -> Element:
    return Element(
        text=text,
        desc=desc,
        resource_id=rid,
        bounds=bounds,
        enabled=enabled,
        clickable=clickable,
    )


class TrackingPhone(FakePhone):
    """ScriptedPhone-style fake that records every shell call and app start."""

    def __init__(self, *, fore: str = "", accounts_user11: list[str] | None = None) -> None:
        super().__init__(guard=fake_account_guard())
        self.current = 11
        self._fore = fore
        self.accounts_user11 = list(accounts_user11 or [])
        self.notification_dump = ""
        self.stopped: list[tuple[str, int]] = []
        self.started: list[tuple[str, int]] = []
        self.shell_calls: list[str] = []
        self.on_start = None

    def fore_app(self) -> tuple[str, str]:
        return (self._fore, "MainActivity")

    def start_app(self, package: str, user: int = 0) -> None:
        super().start_app(package, user)
        self.started.append((package, user))
        self._fore = package
        if self.on_start is not None:
            self.on_start(package, user)

    def force_stop(self, package: str, user: int = 0) -> None:
        super().force_stop(package, user)
        self.stopped.append((package, user))

    def shell(self, command: str, timeout: float = 30.0) -> str:
        self.shell_calls.append(command)
        if command.startswith("dumpsys account"):
            lines = ["User UserInfo{0:Owner:13} serialNo=0:", "User UserInfo{11:US 1:410} serialNo=11:"]
            for acct in self.accounts_user11:
                lines.append(f"  Account {{name={acct}, type=com.google}}")
            return "\n".join(lines)
        if command.startswith("dumpsys notification"):
            return self.notification_dump
        return super().shell(command, timeout=timeout)


class SignupScreen:
    """Fixture-driven Screen simulator that can advance state after typing."""

    def __init__(self, initial_state: str, states: dict[str, object], phone: TrackingPhone) -> None:
        self.state = initial_state
        self.states = states
        self.phone = phone
        self.taps: list[str] = []
        self.typed: list[str] = []
        self.secrets_typed: list[tuple[int, int]] = []
        self._focused_text = ""
        self.last_xml = ""
        self.cleared = 0
        self.hid = 0
        self.enable_buttons_after_typing = True
        self._on_tap = None
        self._on_type = None

    def set_transitions(self, *, on_tap=None, on_swipe=None, on_back=None, on_type=None) -> None:
        self._on_tap = on_tap
        self._on_swipe = on_swipe
        self._on_back = on_back
        self._on_type = on_type

    def elements(self) -> list[Element]:
        spec = self.states[self.state]
        if callable(spec):
            els = list(spec(self))
            self.last_xml = "<hierarchy>" + "".join(
                f'<node text="{e.text}" content-desc="{e.desc}" resource-id="{e.resource_id}" bounds="[0,0][100,100]" />'
                for e in els
            ) + "</hierarchy>"
            return els
        if isinstance(spec, str):
            path = FIXTURES / spec
            self.last_xml = path.read_text(encoding="utf-8-sig")
            els = load_xml_fixture(path)
            if self._focused_text and self.enable_buttons_after_typing:
                updated: list[Element] = []
                for e in els:
                    if not e.enabled and e.text in ("Continue", "Next", "Log in"):
                        updated.append(
                            Element(
                                text=e.text,
                                desc=e.desc,
                                resource_id=e.resource_id,
                                bounds=e.bounds,
                                enabled=True,
                                clickable=e.clickable,
                            )
                        )
                    else:
                        updated.append(e)
                return updated
            return els
        els = list(spec)
        self.last_xml = "<hierarchy>" + "".join(
            f'<node text="{e.text}" content-desc="{e.desc}" resource-id="{e.resource_id}" bounds="[0,0][100,100]" />'
            for e in els
        ) + "</hierarchy>"
        return els

    def tap(self, element: Element) -> None:
        label = (element.text or element.desc or element.resource_id or "unnamed").strip()
        self.taps.append(label)
        if self._on_tap is not None:
            self._on_tap(label, element, self)

    def long_press(self, element: Element) -> None:
        self.taps.append(f"long:{element.text or element.desc}")

    def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110, index: int = 0) -> None:
        self.typed.append(text)
        self._focused_text = text
        if self._on_type is not None:
            self._on_type(text, self)

    def type_secret(self, secret: Secret, index: int = 1) -> None:
        val = secret.reveal()
        self.secrets_typed.append((index, len(val)))
        del val

    def set_text(self, text: str) -> None:
        self.type_text(text)

    def clear_field(self) -> None:
        self._focused_text = ""
        self.cleared += 1

    def press_back(self) -> None:
        self.taps.append("back")
        if getattr(self, "_on_back", None) is not None:
            self._on_back(self)

    def hide_keyboard(self) -> None:
        self.hid += 1

    def swipe_up(self) -> None:
        self.taps.append("swipe_up")
        if getattr(self, "_on_swipe", None) is not None:
            self._on_swipe(self)

    def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 20) -> None:
        self.taps.append(f"drag:{x1},{y1}->{x2},{y2}")

    def screenshot(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"PNG")

    def size(self) -> tuple[int, int]:
        return (1080, 2400)

    def clipboard(self) -> str | None:
        return None

    def focused_text(self) -> str | None:
        return self._focused_text or None

    def dump_xml(self) -> str:
        return self.last_xml


# ----------------------------- local Node worker server -----------------------------

NODE_SERVER_JS = r"""
import http from 'node:http';
import { pathToFileURL } from 'node:url';
console.log = (...a) => console.error(...a);
const worker = (await import(pathToFileURL(process.env.WORKER_JS).href)).default;
const realNow = Date.now.bind(Date);
let virtualNow = realNow();
Date.now = () => virtualNow;
const kvStore = new Map();
const kv = {
  async get(key, type) {
    const it = kvStore.get(key);
    if (!it) return null;
    if (it.expiresAt !== null && it.expiresAt <= virtualNow) { kvStore.delete(key); return null; }
    if (type === 'json') { try { return JSON.parse(it.value); } catch (e) { return null; } }
    return it.value;
  },
  async put(key, value, opts) {
    const ttl = opts && opts.expirationTtl ? Number(opts.expirationTtl) : 0;
    kvStore.set(key, { value: String(value), expiresAt: ttl > 0 ? virtualNow + ttl * 1000 : null });
  }
};
const state = { autoClicks: 0, forwarded: [], discordPosts: [] };
const env = {
  FORWARD_TO: 'copy@gmail.test',
  DISCORD_WEBHOOK_URL: 'https://discord.com/api/webhooks/e2e-test',
  DEVLOOP_API_TOKEN: process.env.DEVLOOP_API_TOKEN || 'devloop-test-token',
  CODES_KV: kv
};
globalThis.fetch = async (input, init = {}) => {
  const u = typeof input === 'string' ? input : (input && input.url ? input.url : String(input));
  if (u.indexOf('discord.com') !== -1 || u === env.DISCORD_WEBHOOK_URL) {
    let content = '';
    try { content = JSON.parse(String(init && init.body ? init.body : '{}')).content || ''; } catch (e) {}
    state.discordPosts.push(content);
    return new Response('', { status: 204 });
  }
  state.autoClicks += 1;
  return new Response('<html>ok</html>', { status: 200 });
};
function readBody(req) {
  return new Promise((resolve) => {
    const chunks = [];
    req.on('data', (c) => chunks.push(c));
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
  });
}
function sendJson(res, status, obj) {
  const body = JSON.stringify(obj);
  res.writeHead(status, { 'Content-Type': 'application/json' });
  res.end(body);
}
const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, 'http://127.0.0.1');
    if (req.method === 'POST' && url.pathname === '/__inject-email') {
      const payload = JSON.parse((await readBody(req)) || '{}');
      const pending = [];
      const ctx = { waitUntil: (p) => { pending.push(Promise.resolve(p)); }, passThroughOnException: () => {} };
      const message = {
        to: payload.to,
        from: payload.from || '',
        raw: payload.raw || '',
        forward: async (dest) => { state.forwarded.push(dest); }
      };
      await worker.email(message, env, ctx);
      await Promise.all(pending);
      const alias = String(payload.to || '').trim().toLowerCase();
      const rawKv = await kv.get('code:' + alias, null);
      let kvEntry = null;
      if (rawKv !== null) { try { kvEntry = JSON.parse(rawKv); } catch (e) { kvEntry = rawKv; } }
      sendJson(res, 200, { autoClicks: state.autoClicks, forwarded: state.forwarded, discordPosts: state.discordPosts, kvEntry });
      return;
    }
    if (req.method === 'POST' && url.pathname === '/__advance-time') {
      const payload = JSON.parse((await readBody(req)) || '{}');
      const secs = Number(payload.seconds || 0);
      virtualNow += secs * 1000;
      for (const [k, v] of kvStore.entries()) { if (v.expiresAt !== null && v.expiresAt <= virtualNow) kvStore.delete(k); }
      sendJson(res, 200, { now: virtualNow, advancedSeconds: secs });
      return;
    }
    const host = req.headers.host || ('127.0.0.1:' + process.env.PORT);
    const fullUrl = 'http://' + host + req.url;
    const request = new Request(fullUrl, { method: req.method, headers: { authorization: req.headers.authorization || '' } });
    const response = await worker.fetch(request, env, { waitUntil: () => {}, passThroughOnException: () => {} });
    const text = await response.text();
    const headers = {};
    response.headers.forEach((v, k) => { headers[k] = v; });
    res.writeHead(response.status, headers);
    res.end(text);
    return;
  } catch (err) {
    sendJson(res, 500, { error: String((err && err.stack) || err) });
  }
});
server.listen(Number(process.env.PORT), '127.0.0.1', () => { process.stderr.write('READY ' + process.env.PORT + '\n'); });
"""


def _node_script_one_line() -> str:
    lines = [ln.strip() for ln in NODE_SERVER_JS.splitlines() if ln.strip()]
    return " ".join(lines)


# ----------------------------- local fake Chameleon server -----------------------------

def _make_chameleon_handler(state: dict):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: N802 - quiet test output
            return

        def _send(self, status: int, obj: dict) -> None:
            body = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict:
            n = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(n) if n else b"{}"
            return json.loads(raw.decode("utf-8") or "{}")

        def do_GET(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/v1/email-accounts":
                with state["lock"]:
                    items = json.loads(json.dumps(state["accounts"]))
                self._send(200, {"items": items})
                return
            self._send(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            path = self.path.split("?", 1)[0]
            payload = self._read_json()
            if path == "/v1/email-accounts":
                with state["lock"]:
                    acct_id = f"email-acct-{state['next_id']}"
                    state["next_id"] += 1
                    rec = {
                        "id": acct_id,
                        "address": str(payload.get("address") or "").strip().lower(),
                        "provider": payload.get("provider") or "",
                        "health": payload.get("health") or "ok",
                        "notes": payload.get("notes") or "",
                        "assignments": [],
                    }
                    state["accounts"].append(rec)
                self._send(200, rec)
                return
            if path == "/v1/email-assignments":
                with state["lock"]:
                    acct = next(
                        (a for a in state["accounts"] if a["id"] == payload.get("email_account_id")),
                        None,
                    )
                    if acct is None:
                        self._send(404, {"error": "email account not found"})
                        return
                    assignment = {
                        "email_account_id": payload.get("email_account_id"),
                        "brand_profile_id": payload.get("brand_profile_id"),
                        "platform": payload.get("platform"),
                        "ended_at": None,
                    }
                    acct["assignments"].append(assignment)
                self._send(200, {"ok": True, "assignment": assignment})
                return
            self._send(404, {"error": "not found"})

    return Handler


# ----------------------------- small HTTP helpers -----------------------------

def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _post_json(url: str, payload: dict) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8") or "{}")


def _get_status(url: str, token: str) -> tuple[int, str]:
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return int(getattr(resp, "status", 200)), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read().decode("utf-8", "replace")


# ----------------------------- the single offline E2E test -----------------------------

def test_devloop_e2e_offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if not WORKER_JS.is_file() or not MAIL_READER_PY.is_file() or shutil.which("node") is None:
        pytest.skip("sibling Devloop/ClipMaker worktrees or node runtime not available")

    # Fake Chameleon with the brand's existing YouTube Gmail account.
    cham_state: dict = {
        "accounts": [
            {
                "id": "gmail-mid-1",
                "address": "yt-mid@gmail.com",
                "provider": "gmail",
                "health": "ok",
                "notes": "youtube gmail",
                "assignments": [
                    {
                        "email_account_id": "gmail-mid-1",
                        "brand_profile_id": "yt-prof-1",
                        "platform": "youtube",
                        "ended_at": None,
                    }
                ],
            }
        ],
        "next_id": 1,
        "lock": threading.Lock(),
    }
    cham_server = ThreadingHTTPServer(("127.0.0.1", 0), _make_chameleon_handler(cham_state))
    cham_server.daemon_threads = True
    cham_thread = threading.Thread(target=cham_server.serve_forever, daemon=True)
    cham_thread.start()
    cham_port = cham_server.server_address[1]

    # Real worker.js in a local Node subprocess.
    port = _free_port()
    worker_url = f"http://127.0.0.1:{port}"
    node_exe = shutil.which("node") or "node"
    env = os.environ.copy()
    env["WORKER_JS"] = str(WORKER_JS)
    env["PORT"] = str(port)
    env["DEVLOOP_API_TOKEN"] = TOKEN
    proc = subprocess.Popen(
        [node_exe, "--input-type=module", "-e", _node_script_one_line()],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    stderr_lines: list[str] = []

    def _drain_stderr() -> None:
        try:
            for line in proc.stderr or []:
                stderr_lines.append(line)
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=_drain_stderr, daemon=True).start()
    registry: Registry | None = None
    try:
        ready = False
        deadline = time.monotonic() + 45.0
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            try:
                _post_json(worker_url + "/__advance-time", {"seconds": 0})
                ready = True
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.05)
        assert ready, f"worker Node server did not start: {''.join(stderr_lines)}"

        # a) Temp SQLite Registry with brand + existing YouTube Gmail account.
        registry = Registry(tmp_path / "robot.db")
        registry.add_brand(
            "brand-mid-1",
            "Midnight Clips",
            {"home": "ID"},
            accounts=[
                {
                    "platform": "youtube",
                    "profile_id": "yt-prof-1",
                    "email_account_id": "gmail-mid-1",
                    "email": "yt-mid@gmail.com",
                    "handle": "@midnightclips",
                }
            ],
        )
        chameleon = Chameleon(f"http://127.0.0.1:{cham_port}", "cham-token")

        # b) create_and_link_alias -> random @devloop.store alias for tiktok + instagram.
        linked = create_and_link_alias(
            chameleon=chameleon,
            registry=registry,
            brand_id="brand-mid-1",
            brand_name="Midnight Clips",
            platforms=("tiktok", "instagram"),
            profile_ids={"tiktok": "tt-prof-1", "instagram": "ig-prof-1"},
        )
        alias = str(linked["address"])
        assert alias.endswith("@devloop.store"), alias
        assert "midnight" not in alias and "clips" not in alias and "brand" not in alias, alias

        with cham_state["lock"]:
            alias_acct = next((a for a in cham_state["accounts"] if a["address"] == alias), None)
            yt_acct = next((a for a in cham_state["accounts"] if a["address"] == "yt-mid@gmail.com"), None)
        assert alias_acct is not None, cham_state["accounts"]
        assert alias_acct["id"] == linked["email_account_id"]
        assert alias_acct["provider"] == "devloop"
        assert {
            (a["brand_profile_id"], a["platform"])
            for a in alias_acct["assignments"]
            if a["ended_at"] is None
        } == {("tt-prof-1", "tiktok"), ("ig-prof-1", "instagram")}
        assert yt_acct is not None and yt_acct["id"] == "gmail-mid-1" and yt_acct["provider"] == "gmail"
        assert [(a["brand_profile_id"], a["platform"]) for a in yt_acct["assignments"]] == [
            ("yt-prof-1", "youtube")
        ]

        brand = registry.brand("brand-mid-1")
        assert brand is not None
        by_platform = {a["platform"]: a for a in brand.accounts}
        assert len(brand.accounts) == 3
        assert by_platform["youtube"]["email"] == "yt-mid@gmail.com"
        assert by_platform["youtube"]["email_account_id"] == "gmail-mid-1"
        assert by_platform["youtube"]["profile_id"] == "yt-prof-1"
        for plat, pid in (("tiktok", "tt-prof-1"), ("instagram", "ig-prof-1")):
            assert by_platform[plat]["email"] == alias
            assert by_platform[plat]["email_account_id"] == linked["email_account_id"]
            assert by_platform[plat]["profile_id"] == pid

        # c) TikTok verification email (link + code) through real worker.js.
        tiktok_raw = (
            "From: TikTok <noreply@tiktok.com>\r\n"
            f"To: {alias}\r\n"
            "Subject: Verify your TikTok email\r\n"
            "MIME-Version: 1.0\r\n"
            'Content-Type: text/plain; charset="utf-8"\r\n'
            "\r\n"
            "Hi,\r\n\r\n"
            "Your TikTok verification code is 391042.\r\n"
            "Or verify with this link: https://www.tiktok.com/accounts/verify?token=tok123abc\r\n"
            "\r\nTikTok\r\n"
        )
        res_tt = _post_json(
            worker_url + "/__inject-email",
            {"to": alias, "from": "noreply@tiktok.com", "raw": tiktok_raw},
        )
        assert res_tt["autoClicks"] == 0, res_tt
        assert FORWARD_TO in res_tt["forwarded"], res_tt
        assert any("391042" in p for p in res_tt["discordPosts"]), res_tt["discordPosts"]
        kv_tt = res_tt["kvEntry"]
        entry_tt = kv_tt[-1] if isinstance(kv_tt, list) else kv_tt
        assert set(entry_tt.keys()) == {"alias", "sender", "code", "time"}, entry_tt
        assert entry_tt["alias"] == alias.lower()
        assert entry_tt["code"] == "391042"
        assert "body" not in json.dumps(kv_tt).lower()
        assert "https://" not in json.dumps(kv_tt)

        # d) TikTok signup reads the code from the real worker over HTTP, no Gmail at all.
        monkeypatch.setenv("DEVLOOP_API_URL", worker_url)
        monkeypatch.setenv("DEVLOOP_API_TOKEN", TOKEN)
        DevloopCodeReader._CONSUMED_CODES.clear()  # type: ignore[attr-defined]
        DevloopCodeReader._SNAPSHOT_SINCE.clear()  # type: ignore[attr-defined]
        monkeypatch.setattr(time, "sleep", lambda _s: None)

        phone = TrackingPhone(fore=TIKTOK_PKG)
        signed_in = [
            el("For You"),
            el("Edit profile"),
            el("@midnight.clips"),
            el("Profile", bounds=(48, 2200, 980, 2320), clickable=True),
        ]
        states = {
            "signup_choice": "tiktok_signup_choice.xml",
            "signup_phone": "tiktok_signup_phone_tab.xml",
            "signup_email": "tiktok_signup_email_tab.xml",
            "su_code": "tiktok_signup_code_form.xml",
            "profile_out": signed_in,
        }
        screen = SignupScreen("signup_choice", states, phone)

        def on_tap(label: str, _elem: Element, scr: SignupScreen) -> None:
            if scr.state == "signup_choice" and label == "Use phone or email":
                scr._focused_text = ""
                scr.state = "signup_phone"
            elif scr.state == "signup_phone" and label == "Email":
                scr._focused_text = ""
                scr.state = "signup_email"
            elif scr.state == "signup_email" and label == "Continue":
                scr.state = "su_code"

        def on_type(text: str, scr: SignupScreen) -> None:
            if scr.state == "su_code" and re.fullmatch(r"\d{6}", text or ""):
                scr.state = "profile_out"

        screen.set_transitions(on_tap=on_tap, on_type=on_type)
        login = TikTokLogin(
            phone,
            screen,  # type: ignore[arg-type]
            None,
            user=11,
            incidents_dir=tmp_path,
            code_provider=lambda: "",
        )
        result = login.signup_account(alias, Secret("TestPass123!"), TIKTOK_PKG, dry_run=False)
        assert result.ok is True, result
        assert result.handle == "@midnight.clips", result
        assert "391042" in screen.typed, screen.typed
        assert not any("dumpsys notification" in c for c in phone.shell_calls), phone.shell_calls
        assert all(pkg != "com.google.android.gm" for pkg, _user in phone.started), phone.started

        # e) Instagram verification email with link + Meta footer -> code wins, no auto click.
        instagram_raw = (
            "From: Instagram <security@mail.instagram.com>\r\n"
            f"To: {alias}\r\n"
            "Subject: Verify your email for Instagram\r\n"
            "MIME-Version: 1.0\r\n"
            'Content-Type: text/plain; charset="utf-8"\r\n'
            "\r\n"
            "Hi,\r\n\r\n"
            "Your Instagram confirmation code is 604819.\r\n"
            "Confirm your email: https://www.instagram.com/accounts/confirm_email/xyz/\r\n"
            "\r\n"
            "Meta Platforms, Inc., 1601 Willow Road, Menlo Park, CA 94025\r\n"
        )
        res_ig = _post_json(
            worker_url + "/__inject-email",
            {"to": alias, "from": "security@mail.instagram.com", "raw": instagram_raw},
        )
        assert res_ig["autoClicks"] == 0, res_ig
        kv_ig = res_ig["kvEntry"]
        entries_ig = kv_ig if isinstance(kv_ig, list) else [kv_ig]
        codes = [str(e.get("code")) for e in entries_ig if isinstance(e, dict)]
        assert "604819" in codes, entries_ig
        assert "94025" not in codes, entries_ig
        ig_entry = next(e for e in entries_ig if isinstance(e, dict) and e.get("code") == "604819")
        assert set(ig_entry.keys()) == {"alias", "sender", "code", "time"}, ig_entry

        # f) ClipMaker mail_reader make_mail_reader + wait_code reads 604819 from worker.
        mod_spec = importlib.util.spec_from_file_location("clipmaker_mail_reader_e2e", MAIL_READER_PY)
        assert mod_spec is not None and mod_spec.loader is not None
        mail_reader_mod = importlib.util.module_from_spec(mod_spec)
        mod_spec.loader.exec_module(mail_reader_mod)
        reader = mail_reader_mod.make_mail_reader(alias, devloop_url=worker_url, devloop_token=TOKEN)
        fetched_code = asyncio.run(reader.wait_code("instagram", timeout_s=5.0))
        assert fetched_code == "604819", fetched_code
        asyncio.run(reader.close())

        # g) Real worker GET /code: bad token 401; after 601s virtual time valid token 404.
        code_url = worker_url + "/code?to=" + urllib.parse.quote(alias)
        status_bad, body_bad = _get_status(code_url, "wrong-token")
        assert status_bad == 401, (status_bad, body_bad)
        adv = _post_json(worker_url + "/__advance-time", {"seconds": 601})
        assert adv["advancedSeconds"] == 601
        status_expired, body_expired = _get_status(code_url, TOKEN)
        assert status_expired == 404, (status_expired, body_expired)
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                proc.kill()
        cham_server.shutdown()
        cham_server.server_close()
        if registry is not None:
            registry.close()
