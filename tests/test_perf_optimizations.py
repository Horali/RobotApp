"""Regression tests for RobotApp performance and reliability optimizations (--fake / loopback only).

Covers:
- Persistent interactive ADB daemon TCP socket (`127.0.0.1:<ephemeral>`), non-zero exit handling,
  and auto-reconnect self-healing on socket drop (zero subprocess spawns, never touches host :5037)
- `AdbPhone` component cache + invalidation and immutable `ro.*` prop cache
- `batch_shell` multi-command batching + plain `FakePhone` fallback
- `StepRunner` Guard 0.5 `u2` disconnect recovery + `last_seen` / `before_seen` snapshot reuse
- Platform reliability regressions (IG `_on_profile_page`, YT secondary-space `paste_in_chrome`,
  TikTok late `SHARE_SHEET`, and mid-upload `u2` disconnect self-healing)
- Upload Sandwich single post-engage (`skip_engage`) and `pre_browse` -> `already_open` continuity
- `TouchSynthesizer` dataset index cache reuse
"""

from __future__ import annotations

import socket
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from robotapp import sitting as sitting_mod
from robotapp.adb import AdbError, AdbPhone, batch_shell
from robotapp.fake import FakePhone, FakeScreen, fake_guard
from robotapp.journal import Journal
from robotapp.post.base import POSTED, PostSpec
from robotapp.post.instagram import INSTAGRAM, InstagramPoster
from robotapp.post.tiktok import TIKTOK_US, TikTokPoster
from robotapp.post.youtube import YOUTUBE, YouTubePoster
from robotapp.recovery import RecoveryContext, Step, StepRunner
from robotapp.sitting import Sitting
from robotapp.touch_model import TouchSynthesizer
from robotapp.ui import Element, Signature


def _el(text: str = "", desc: str = "", rid: str = "", bounds=(0, 0, 100, 100), clickable: bool = False) -> Element:
    return Element(text=text, desc=desc, resource_id=rid, bounds=bounds, clickable=clickable)


# ==============================================================================
# 1. Persistent ADB Daemon Socket & Transport Caching (local loopback mock only)
# ==============================================================================
class _MockAdbServer:
    """Minimal local loopback mock implementing ADB daemon `host:transport:` + interactive `shell:`."""

    def __init__(self, *, drop_after_cmds: int = 0) -> None:
        self.drop_after_cmds = drop_after_cmds
        self.socket_requests = 0
        self.shell_sessions = 0
        self.executed_cmds: list[str] = []
        self._stop = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(8)
        self._sock.settimeout(0.2)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _recv_exact(self, conn: socket.socket, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                return bytes(buf)
            buf.extend(chunk)
        return bytes(buf)

    def _eval_cmd(self, cmd: str) -> tuple[str, int]:
        cmd = cmd.strip()
        if cmd == "fail_cmd":
            return "boom stderr", 7
        if cmd.startswith("getprop ro.build.version.sdk"):
            return "33", 0
        if cmd.startswith("getprop persist.sys.timezone"):
            return "America/New_York", 0
        if cmd.startswith("cmd package resolve-activity"):
            return "priority=0\ncom.example.app/.MainActivity", 0
        if cmd.startswith("am start "):
            if "BROKEN" in cmd:
                return "Error: Activity class does not exist.", 1
            return "Starting: Intent", 0
        if cmd == "echo multi":
            return "line1\nline2", 0
        return f"ok:{cmd}", 0

    def _handle_client(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(3.0)
            while not self._stop.is_set():
                hdr = self._recv_exact(conn, 4)
                if len(hdr) < 4:
                    return
                length = int(hdr.decode("ascii"), 16)
                payload = self._recv_exact(conn, length).decode("utf-8", "replace")
                self.socket_requests += 1
                if payload.startswith("host:transport:"):
                    conn.sendall(b"OKAY")
                    continue
                if payload == "shell:":
                    self.shell_sessions += 1
                    conn.sendall(b"OKAY")
                    buf = ""
                    cmd_in_session = 0
                    while not self._stop.is_set():
                        data = conn.recv(4096)
                        if not data:
                            return
                        buf += data.decode("utf-8", "replace")
                        while "\n" in buf:
                            line, buf = buf.split("\n", 1)
                            line = line.strip()
                            if not line:
                                continue
                            # Extract inner command and sentinel from `<cmd>; printf '\n<sentinel>:%d\n' $?`
                            marker = "__ROBOT_DONE_"
                            m_idx = line.find(marker)
                            if m_idx != -1:
                                end_tok = line.find(":%d", m_idx)
                                sentinel = line[m_idx:end_tok]
                                inner = line.split("; printf ", 1)[0].strip()
                                if inner.startswith("{ ") and inner.endswith("} 2>&1"):
                                    inner = inner[2:-6].strip().rstrip(";").strip()
                            else:
                                sentinel = ""
                                inner = line
                            self.executed_cmds.append(inner)
                            cmd_in_session += 1
                            if self.drop_after_cmds and self.shell_sessions == 1 and cmd_in_session == self.drop_after_cmds:
                                return  # simulate abrupt transport drop mid-command
                            out, rc = self._eval_cmd(inner)
                            if sentinel:
                                resp = f"{out}\n{sentinel}:{rc}\n" if out else f"\n{sentinel}:{rc}\n"
                            else:
                                resp = f"{out}\n"
                            conn.sendall(resp.encode("utf-8"))
                else:
                    conn.sendall(b"FAIL000bunsupported")
                    return
        except OSError:
            return
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

    def close(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass


def test_adb_persistent_shell_zero_spawns_and_self_heals_on_drop(monkeypatch) -> None:
    import robotapp.adb as adb_mod

    server = _MockAdbServer(drop_after_cmds=3)
    try:
        def _forbid_subprocess(*_a, **_kw):
            raise AssertionError("subprocess.run must not be called when persistent socket works")

        monkeypatch.setattr(adb_mod.subprocess, "run", _forbid_subprocess)
        phone = AdbPhone(Path("adb"), "mock-serial-1", guard=fake_guard(), adb_port=server.port)
        # Keep _relink lightweight in mock test (no host adb calls).
        monkeypatch.setattr(phone, "_relink", lambda: True)

        assert phone.shell("echo multi") == "line1\nline2"
        assert phone.shell("ping1") == "ok:ping1"
        # Command #3 drops the socket in session 1 -> transparent reconnect into session 2!
        assert phone.shell("ping_after_drop") == "ok:ping_after_drop"
        assert server.shell_sessions == 2

        with pytest.raises(AdbError) as exc_info:
            phone.shell("fail_cmd")
        assert exc_info.value.code == 7
        phone.close()
    finally:
        server.close()


def test_adb_component_and_immutable_prop_caches() -> None:
    server = _MockAdbServer()
    try:
        phone = AdbPhone(Path("adb"), "mock-serial-2", guard=fake_guard(), adb_port=server.port)
        assert phone.prop("ro.build.version.sdk") == "33"
        assert phone.prop("ro.build.version.sdk") == "33"
        assert sum(1 for c in server.executed_cmds if "ro.build.version.sdk" in c) == 1

        # Mutable props must NOT be cached.
        assert phone.prop("persist.sys.timezone") == "America/New_York"
        assert phone.prop("persist.sys.timezone") == "America/New_York"
        assert sum(1 for c in server.executed_cmds if "persist.sys.timezone" in c) == 2

        # start_app resolves activity once and caches it for subsequent calls.
        phone.start_app("com.example.app", 10)
        phone.start_app("com.example.app", 10)
        assert sum(1 for c in server.executed_cmds if "resolve-activity" in c) == 1
        assert sum(1 for c in server.executed_cmds if c.startswith("am start ")) == 2
        phone.close()
    finally:
        server.close()


def test_batch_shell_batches_on_supported_phone_and_falls_back_on_fake_phone() -> None:
    plain = FakePhone(guard=fake_guard())
    assert batch_shell(plain, ["echo a", "echo b"]) is None

    class _BatchPhone(FakePhone):
        SUPPORTS_SHELL_BATCH = True

        def __init__(self) -> None:
            super().__init__(guard=fake_guard())
            self.calls: list[str] = []

        def shell(self, command: str, timeout: int = 60) -> str:
            self.calls.append(command)
            parts = [p.strip() for p in command.split(";")]
            out: list[str] = []
            for p in parts:
                if p.startswith("echo "):
                    out.append(p[5:].strip("'\""))
                elif p == "cmd1":
                    out.append("alpha")
                elif p == "cmd2":
                    out.append("beta")
            return "\n".join(out)

    bp = _BatchPhone()
    res = batch_shell(bp, ["cmd1", "cmd2"])
    assert res == ["alpha", "beta"]
    assert len(bp.calls) == 1


# ==============================================================================
# 2. StepRunner Recovery & Snapshot Handoff
# ==============================================================================
def test_step_runner_guard05_recovers_transient_u2_drop_and_reuses_fresh_snapshot(tmp_path: Path) -> None:
    phone = FakePhone(guard=fake_guard())
    home_els = [_el("For You"), _el("Profile")]
    next_els = [_el("Add description"), _el("Post", clickable=True)]

    class _FlakyScreen(FakeScreen):
        def __init__(self) -> None:
            super().__init__(home_els)
            self.reads = 0
            self.dropped = False

        def elements(self) -> list[Element]:
            self.reads += 1
            if not self.dropped:
                self.dropped = True
                raise RuntimeError("uiautomator2 server disconnected")
            return super().elements()

    screen = _FlakyScreen()
    reconnected = [0]

    def _reconnect():
        reconnected[0] += 1
        return screen

    ctx = RecoveryContext(
        phone=phone,
        screen=screen,
        platform="tiktok",
        package=TIKTOK_US,
        user=10,
        incidents_dir=tmp_path / "inc",
        reconnect_screen=_reconnect,
        sleep=lambda _s: None,
    )
    runner = StepRunner(ctx)
    home_sig = Signature("home", any_of=("For You",))
    post_sig = Signature("post", any_of=("Add description",))

    def _step1():
        screen.show(next_els)
        runner.note_seen(next_els)
        return "step1_ok"

    assert runner.run(Step("s1", _step1, expect_before=home_sig, expect_after=post_sig, budget=1)) == "step1_ok"
    assert reconnected[0] == 1
    reads_after_s1 = screen.reads
    assert runner.last_seen == next_els

    captured_before: list[list[Element] | None] = []

    def _step2():
        captured_before.append(runner.take_before_seen())
        return "step2_ok"

    assert runner.run(Step("s2", _step2, expect_before=post_sig, budget=1), reuse_seen=True) == "step2_ok"
    assert captured_before == [next_els]
    # Zero extra UI XML dumps for step 2 when reusing verified fresh snapshot from step 1!
    assert screen.reads == reads_after_s1


# ==============================================================================
# 3. Cross-Platform Reliability & Self-Healing Regressions
# ==============================================================================
def test_instagram_profile_detection_does_not_confuse_home_following_tab() -> None:
    home_with_following = [_el("For you"), _el("Following"), _el("Your story"), _el("Home"), _el("Profile")]
    profile_page = [_el("Edit profile"), _el("Followers"), _el("Following"), _el("@brand")]
    assert InstagramPoster._on_profile_page(home_with_following) is False
    assert InstagramPoster._on_profile_page(profile_page) is True


def test_youtube_read_link_falls_back_to_paste_in_chrome_in_secondary_space(tmp_path: Path, monkeypatch) -> None:
    import robotapp.clip as clip_mod

    phone = FakePhone(guard=fake_guard())
    j = Journal(tmp_path / "robot.db")
    j.start_job("j-yt-chrome", "post")

    class _NoClipNoSearchScreen(FakeScreen):
        def __init__(self) -> None:
            super().__init__([
                _el("Home", desc="Home", bounds=(0, 2200, 200, 2360), clickable=True),
                _el("You", desc="You", bounds=(820, 2200, 1080, 2360), clickable=True),
            ])
            self.state = "home"

        def elements(self) -> list[Element]:
            if self.state == "you":
                return [_el("View channel", bounds=(40, 300, 500, 360), clickable=True)]
            if self.state == "channel":
                return [_el(desc="More actions", bounds=(900, 900, 1040, 1000), clickable=True)]
            if self.state == "menu":
                return [_el("Share", bounds=(100, 1400, 900, 1500), clickable=True)]
            if self.state == "share":
                return [_el("Copy link", bounds=(100, 1600, 900, 1700), clickable=True), _el("Share to")]
            return super().elements()

        def tap(self, element: Element) -> None:
            lbl = (element.text or element.desc or "").strip()
            if lbl == "You":
                self.state = "you"
            elif lbl == "View channel":
                self.state = "channel"
            elif lbl == "More actions":
                self.state = "menu"
            elif lbl == "Share":
                self.state = "share"

        def clipboard(self) -> str | None:
            return None  # Android 13 secondary space hides clipboard from u2

    called_chrome = [0]

    def _fake_paste(ph, sc, user, pattern):
        called_chrome[0] += 1
        assert user == 11
        return "https://youtube.com/shorts/SpaceClip99"

    monkeypatch.setattr(clip_mod, "paste_in_chrome", _fake_paste)
    poster = YouTubePoster(phone, _NoClipNoSearchScreen(), j, "j-yt-chrome", package=YOUTUBE, user=11)
    url = poster._read_link()
    j.close()

    assert called_chrome[0] == 1
    assert url == "https://youtube.com/shorts/SpaceClip99"


def test_instagram_wait_shared_self_heals_transient_u2_disconnect(tmp_path: Path, monkeypatch) -> None:
    from robotapp.post import instagram as ig_mod

    now = [0.0]
    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s), time=lambda: now[0])
    monkeypatch.setattr(ig_mod, "time", clock)

    reads = [0]

    class _DropOnceScreen(FakeScreen):
        def elements(self) -> list[Element]:
            reads[0] += 1
            if reads[0] == 1:
                raise RuntimeError("uiautomator2 disconnected mid-upload")
            return [_el("Your reel has been shared"), _el("For you"), _el("Your story")]

    screen = _DropOnceScreen()
    reconnected = [0]
    phone = FakePhone(guard=fake_guard())
    j = Journal(tmp_path / "robot.db")
    j.start_job("j-u2", "post")
    poster = InstagramPoster(
        phone,
        screen,
        j,
        "j-u2",
        package=INSTAGRAM,
        user=10,
        reconnect_screen=lambda: (reconnected.__setitem__(0, reconnected[0] + 1) or screen),
    )
    poster._wait_shared()
    j.close()

    assert reconnected[0] == 1
    assert reads[0] >= 2


# ==============================================================================
# 4. Upload Sandwich Continuity & TouchSynthesizer Index Cache
# ==============================================================================
def test_sitting_upload_sandwich_sets_skip_engage_and_already_open_continuity(tmp_path: Path, monkeypatch) -> None:
    phone = FakePhone(guard=fake_guard())
    screen = FakeScreen([_el("For You"), _el("Profile")])
    journal = Journal(tmp_path / "robot.db")
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"small-clip")

    monkeypatch.setattr(sitting_mod, "post_allowed", lambda: True)
    monkeypatch.setattr(sitting_mod, "build_mode", lambda: True)
    monkeypatch.setattr(sitting_mod, "push_video", lambda p, v, u: "/storage/emulated/10/DCIM/Camera/VID_1.mp4")
    monkeypatch.setattr(sitting_mod, "find_media_uri", lambda p, u, r: "content://media/external/video/media/9")
    monkeypatch.setattr(sitting_mod, "prune_robot_videos", lambda p, u: 0)
    monkeypatch.setattr(sitting_mod, "check_network_mode_for_platforms", lambda *a, **kw: None)

    sandwich_engages: list[tuple[str, tuple[float, float]]] = []
    monkeypatch.setattr(
        sitting_mod,
        "engage",
        lambda ph, mins=(3.0, 5.0), **kw: sandwich_engages.append((str(kw.get("platform")), tuple(mins))) or 180.0,
    )

    observed_flags: list[tuple[bool, bool]] = []

    class _SpyTikTokPoster:
        def __init__(self, *args, **kwargs) -> None:
            self.skip_engage = False
            self.already_open = False

        def post(self, spec: PostSpec, dry_run: bool = False):
            from robotapp.post.base import PostResult

            observed_flags.append((self.skip_engage, self.already_open))
            return PostResult(spec.upload_id, spec.platform, POSTED, url="https://www.tiktok.com/@b/video/1")

    monkeypatch.setattr(sitting_mod, "TikTokPoster", _SpyTikTokPoster)

    sitting = Sitting.from_json({
        "proto": 1,
        "job_id": "j-sandwich",
        "brand": "speed",
        "user": 10,
        "upload_sandwich": {
            "first_pre_browse_minutes": [3, 5],
            "pre_browse_minutes": [2, 4],
            "post_stay_minutes": [3, 5],
            "post_stay_wait_upload": True,
        },
        "posts": [{"upload_id": "u1", "platform": "tiktok", "video": str(clip)}],
    })
    results = sitting_mod.run(sitting, phone, screen, journal, None, lambda _e: None, shots_dir=tmp_path / "shots")
    journal.close()

    assert len(results) == 1 and results[0].ok
    assert observed_flags == [(True, True)]
    # Exactly 1 pre_browse + 1 post_stay = 2 engage calls (zero duplicate poster engage!).
    assert len(sandwich_engages) == 2


def test_touch_synthesizer_shares_cached_dataset_indices() -> None:
    s1 = TouchSynthesizer(seed=1, hardware_profile="infinix_mtk")
    s2 = TouchSynthesizer(seed=2, hardware_profile="infinix_mtk")
    assert s1._indices is s2._indices
    # Separate RNG seeds still generate distinct strokes cleanly.
    st1 = s1.tap(540, 1200)
    st2 = s2.tap(540, 1200)
    assert len(st1.samples) >= 2 and len(st2.samples) >= 2
