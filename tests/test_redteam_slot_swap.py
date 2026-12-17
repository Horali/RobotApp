"""Adversarial red-team regression suite for feat/phone-slot-swap (RT-023 .. RT-037 + S11 provenance).

All tests are strictly offline (no adb, no phone, no live network, no secrets).
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from robotapp import cli, login_policy
from robotapp.account_guard import (
    _check_active_android_user,
    _open_for_identity_check,
    read_app_handle_readonly,
    resolve_expected_account,
)
from robotapp.adb import AdbLinkLostError, AdbPhone
from robotapp.bridge_events import BridgeClient, BridgeError, make_phone_event
from robotapp.config import Settings
from robotapp.errors import NeedsHuman, NonRecoverableStop, RobotError
from robotapp.fake import FakePhone, FakeScreen, fake_account_guard, fake_swap_guard, fake_warmup_guard
from robotapp.journal import Journal
from robotapp.log import Secret
from robotapp.login import common as login_common
from robotapp.login import tiktok as tiktok_login_mod
from robotapp.login.common import AccountResult, sync_gmail_inbox
from robotapp.login.instagram import INSTAGRAM as INSTAGRAM_PKG, InstagramLogin
from robotapp.login.tiktok import (
    GMS_PACKAGE,
    TIKTOK as TIKTOK_PKG,
    TikTokLogin,
    _is_google_chooser_screen,
    _is_google_consent_screen,
)
from robotapp.login.youtube import YouTubeAccount
from robotapp.post.instagram import InstagramPoster
from robotapp.post.tiktok import TikTokPoster
from robotapp.slot_swap import (
    SWAP_APP_ORDER,
    run_guard_check,
    run_queued_swap_jobs,
    run_swap_job,
)
from robotapp.ui import Element, load_xml_fixture
from robotapp.warmup import InstagramWarmup, TikTokWarmup, WarmupSessionDriver, WarmupSpec, brand_files
from robotapp.warmup.fake_screen import FakeWarmupScreen
from robotapp.warmup.nichebench import CapturedScreen, CaseResult
from robotapp.warmup.probe_device import (
    _extract_youtube_handle_robust,
    _match_ocr_handle_in_header,
    _read_instagram_identity_only,
)
from robotapp.warmup.replay_screen import SimClock
from robotapp.window import LockHeld, OutsideWindow

from tests.test_bridge_events import _FakeBridgeServer
from tests.test_slot_swap import _FakeChameleon, _make_brand

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "accounts"


def _el(
    text: str = "",
    *,
    desc: str = "",
    rid: str = "",
    bounds: tuple[int, int, int, int] = (48, 400, 980, 520),
    enabled: bool = True,
    clickable: bool = False,
    selected: bool = False,
) -> Element:
    return Element(
        text=text,
        desc=desc,
        resource_id=rid,
        bounds=bounds,
        enabled=enabled,
        clickable=clickable,
        selected=selected,
    )


class _GooglePhone(FakePhone):
    def __init__(self, *, fore: str = TIKTOK_PKG, accounts_u11: list[str] | None = None) -> None:
        super().__init__(guard=fake_account_guard())
        self.current = 11
        self._fore = fore
        self.accounts_u11 = list(accounts_u11 if accounts_u11 is not None else ["une.clips@gmail.com"])
        self.stopped: list[tuple[str, int]] = []

    def fore_app(self) -> tuple[str, str]:
        return (self._fore, "MainActivity")

    def start_app(self, package: str, user: int = 0) -> None:
        super().start_app(package, user)
        self._fore = package

    def force_stop(self, package: str, user: int = 0) -> None:
        super().force_stop(package, user)
        self.stopped.append((package, user))

    def shell(self, command: str, timeout: float = 30.0) -> str:
        if command.startswith("dumpsys account"):
            lines = [
                "User UserInfo{11:Space 11:410} serialNo=11:",
                f"  Accounts: {len(self.accounts_u11)}",
                *(f"    Account {{name={a}, type=com.google}}" for a in self.accounts_u11),
            ]
            return "\n".join(lines)
        return super().shell(command, timeout=timeout)


class _StateScreen:
    def __init__(self, initial: str, states: dict[str, Any], phone: _GooglePhone) -> None:
        self.state = initial
        self.states = states
        self.phone = phone
        self.taps: list[str] = []
        self.typed: list[str] = []
        self.drags: list[str] = []
        self._on_tap = None
        self._on_back = None

    def set_transitions(self, *, on_tap=None, on_back=None) -> None:
        self._on_tap = on_tap
        self._on_back = on_back

    def elements(self) -> list[Element]:
        spec = self.states[self.state]
        if callable(spec):
            return list(spec(self))
        if isinstance(spec, str):
            return load_xml_fixture(FIXTURES / spec)
        return list(spec)

    def tap(self, element: Element) -> None:
        lbl = (element.text or element.desc or element.resource_id or "unnamed").strip()
        self.taps.append(lbl)
        if self._on_tap:
            self._on_tap(lbl, element, self)

    def press_back(self) -> None:
        self.taps.append("back")
        if self._on_back:
            self._on_back(self)

    def swipe_up(self) -> None:
        self.taps.append("swipe_up")

    def drag(self, x1: int, y1: int, x2: int, y2: int, steps: int = 20) -> None:
        self.drags.append(f"{x1},{y1}->{x2},{y2}")

    def type_text(self, text: str, **_kw: Any) -> None:
        self.typed.append(text)

    def type_secret(self, secret: Any, **_kw: Any) -> None:
        pass

    def hide_keyboard(self) -> None:
        pass

    def screenshot(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"PNG")

    def size(self) -> tuple[int, int]:
        return (1080, 2400)

    def dump_xml(self) -> str:
        return "<hierarchy />"


# ================================================================================================
# RT-023 (CRITICAL): bridge_outbox.jsonl poison-pill deadlock, foreign records, lockless clobber
# ================================================================================================

def test_rt023_flush_outbox_preserves_foreign_records_without_posting(tmp_path: Path) -> None:
    outbox = tmp_path / "bridge_outbox.jsonl"
    foreign_1 = {"endpoint": "/v1/watch-variety/record", "payload": {"video_id": "abc"}}
    foreign_2 = {"topic": "legacy_metric", "value": 42}
    valid_ev = make_phone_event(brand_id="b1", user=11, app="tiktok", kind="watch", data={"watch_s": 10})
    outbox.write_text(
        "\n".join(json.dumps(x) for x in (foreign_1, valid_ev, foreign_2)) + "\n",
        encoding="utf-8",
    )

    posted: list[tuple[str, dict[str, Any]]] = []
    client = BridgeClient("http://127.0.0.1:9", "tok", outbox_path=outbox)
    client._request = lambda m, p, b=None, **_k: (posted.append((p, dict(b or {}))), {"ok": True})[1]  # type: ignore[method-assign]

    sent, remaining = client.flush_outbox()
    assert sent == 1
    assert remaining == 0
    assert len(posted) == 1
    assert posted[0][0] == "/v1/phone/events"
    assert posted[0][1]["kind"] == "watch"

    kept = [json.loads(ln) for ln in outbox.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert kept == [foreign_1, foreign_2]


def test_rt023_foreign_records_in_outbox_do_not_block_send_event(tmp_path: Path) -> None:
    outbox = tmp_path / "bridge_outbox.jsonl"
    foreign = {"endpoint": "/v1/watch-variety/record", "payload": {"k": 1}}
    outbox.write_text(json.dumps(foreign) + "\n", encoding="utf-8")

    posted: list[dict[str, Any]] = []
    client = BridgeClient("http://127.0.0.1:9", "tok", outbox_path=outbox)
    client._request = lambda m, p, b=None, **_k: (posted.append(dict(b or {})), {"ok": True})[1]  # type: ignore[method-assign]

    ok = client.record_event(brand_id="b1", user=11, app="tiktok", kind="guard_ok", data={"ok": True})
    assert ok is True
    assert len(posted) == 1 and posted[0]["kind"] == "guard_ok"
    kept = [json.loads(ln) for ln in outbox.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert kept == [foreign]


@pytest.mark.parametrize("status_code", [400, 403, 422])
def test_rt023_flush_outbox_quarantines_permanent_4xx_without_wedging_fifo(tmp_path: Path, status_code: int) -> None:
    outbox = tmp_path / "bridge_outbox.jsonl"
    poison = make_phone_event(brand_id="b1", user=11, app="tiktok", kind="watch", data={"seq": 1, "poison": True})
    good = make_phone_event(brand_id="b1", user=11, app="tiktok", kind="watch", data={"seq": 2})
    outbox.write_text(json.dumps(poison) + "\n" + json.dumps(good) + "\n", encoding="utf-8")

    delivered: list[int] = []
    client = BridgeClient("http://127.0.0.1:9", "tok", outbox_path=outbox)

    def _fake_req(method: str, path: str, body: dict[str, Any] | None = None, **_k: Any) -> dict[str, Any]:
        if body and body.get("data", {}).get("poison"):
            raise BridgeError(f"rejected HTTP {status_code}", status_code=status_code)
        delivered.append(int(body["data"]["seq"]))  # type: ignore[index]
        return {"ok": True}

    client._request = _fake_req  # type: ignore[method-assign]
    sent, remaining = client.flush_outbox()
    assert sent == 1
    assert remaining == 0
    assert delivered == [2]
    assert not outbox.exists()
    dl = outbox.with_name(f"{outbox.stem}.deadletter.jsonl")
    assert dl.is_file()
    dl_rows = [json.loads(ln) for ln in dl.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(dl_rows) == 1
    assert dl_rows[0]["status_code"] == status_code


def test_rt023_send_event_permanent_422_does_not_poison_outbox(tmp_path: Path) -> None:
    outbox = tmp_path / "bridge_outbox.jsonl"
    client = BridgeClient("http://127.0.0.1:9", "tok", outbox_path=outbox)
    client._request = lambda *a, **k: (_ for _ in ()).throw(BridgeError("bad payload", status_code=422))  # type: ignore[method-assign]

    ok = client.record_event(brand_id="b1", user=11, app="tiktok", kind="watch", data={"bad": 1})
    assert ok is False
    assert client.outbox_count() == 0
    assert client._down_until == 0.0


@pytest.mark.parametrize(
    ("brand_id", "user"),
    [
        ("", 11),
        ("   ", 11),
        ("b1", -1),
        ("b1", 99),
        ("b1", False),
        ("b1", True),
    ],
)
def test_rt023_make_phone_event_validates_brand_id_and_user(brand_id: str, user: Any) -> None:
    with pytest.raises(ValueError):
        make_phone_event(brand_id=brand_id, user=user, app="tiktok", kind="guard_fail", data={})


def test_rt023_run_guard_check_skips_bridge_emit_when_unassigned_user_minus_one(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    bdir = tmp_path / "brands"
    doc = _make_brand("99999999999999999999999999999999", name="LaptopOnly", user=11)
    doc["device"]["mode"] = "laptop"
    doc["device"]["phone_space_user"] = None
    doc["proxy_id"] = None
    brand_files.save_brand_file(doc, bdir)

    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    outbox = settings.bridge_outbox_path
    bridge = BridgeClient("", "", outbox_path=outbox)
    events: list[dict[str, Any]] = []

    res = run_guard_check(
        brand_ref=doc["brand_id"],
        user=None,
        apps=SWAP_APP_ORDER,
        phone=FakePhone(guard=fake_swap_guard()),
        screen=FakeScreen(),
        settings=settings,
        bridge=bridge,
        emit=events.append,
        brands_dir=bdir,
        sleep=lambda _s: None,
    )
    assert res and all(not r.ok for r in res)
    assert any(ev.get("t") == "guard_fail" for ev in events)
    assert bridge.outbox_count() == 0


def test_rt023_concurrent_append_during_flush_preserves_tail_line(tmp_path: Path) -> None:
    outbox = tmp_path / "bridge_outbox.jsonl"
    ev1 = make_phone_event(brand_id="b1", user=11, app="tiktok", kind="watch", data={"seq": 1})
    ev2 = make_phone_event(brand_id="b1", user=11, app="tiktok", kind="watch", data={"seq": 2})
    client = BridgeClient("http://127.0.0.1:9", "tok", outbox_path=outbox)
    client.append_outbox(ev1)

    entered_post = threading.Event()
    allow_post_finish = threading.Event()

    def _slow_req(method: str, path: str, body: dict[str, Any] | None = None, **_k: Any) -> dict[str, Any]:
        entered_post.set()
        allow_post_finish.wait(timeout=5.0)
        return {"ok": True}

    client._request = _slow_req  # type: ignore[method-assign]

    flushed: list[tuple[int, int]] = []
    t = threading.Thread(target=lambda: flushed.append(client.flush_outbox()))
    t.start()
    assert entered_post.wait(timeout=3.0)
    # Concurrent writer appends ev2 while flush_outbox is mid-HTTP!
    assert client.append_outbox(ev2) is True
    allow_post_finish.set()
    t.join(timeout=5.0)

    assert flushed and flushed[0][0] == 1
    assert outbox.is_file(), "newly appended tail event was clobbered by lockless flush rewrite!"
    remaining_rows = [json.loads(ln) for ln in outbox.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert [r["data"]["seq"] for r in remaining_rows] == [2]


def test_rt023_sanitize_value_scrubs_credentials_inside_strings_and_drops_dead_get_slots() -> None:
    assert not hasattr(BridgeClient, "get_slots")
    ev = make_phone_event(
        brand_id="b1",
        user=11,
        app="tiktok",
        kind="swap",
        data={
            "detail": (
                "err Bearer superSecretTok99 and sk-ant-api03-secretXYZ999 "
                "via socks5://alice:MyPass123@1.2.3.4:1080 password=TopSecret1 token=TokValue2"
            ),
            "nested": ["Bearer inlineTok888", "http://user:pw99@host:8080/x"],
        },
    )
    dumped = json.dumps(ev)
    for leaked in ("superSecretTok99", "sk-ant-api03-secretXYZ999", "MyPass123", "TopSecret1", "TokValue2", "inlineTok888", "pw99"):
        assert leaked not in dumped, f"credential {leaked!r} leaked into bridge payload: {dumped}"


# ================================================================================================
# RT-024 (CRITICAL): Google OAuth consent vs chooser misclassification
# ================================================================================================

def test_rt024_consent_classifier_rejects_multi_account_screen_with_continue_button() -> None:
    els = [
        _el("Sign in to TikTok with Google", rid="com.google.android.gms:id/title"),
        _el("other.clips@gmail.com", rid="com.google.android.gms:id/account_name", bounds=(120, 900, 900, 980), clickable=True),
        _el("une.clips@gmail.com", rid="com.google.android.gms:id/account_name", bounds=(120, 1020, 900, 1100), clickable=True),
        _el("Continue as Other", rid="com.google.android.gms:id/continue_button", bounds=(120, 1600, 960, 1720), clickable=True),
    ]
    assert _is_google_consent_screen(els, GMS_PACKAGE) is False
    assert _is_google_chooser_screen(els, GMS_PACKAGE) is True


def test_rt024_consent_classifier_rejects_multiple_account_name_nodes_without_emails() -> None:
    els = [
        _el("Sign in to TikTok with Google", rid="com.google.android.gms:id/title"),
        _el("Account A", rid="com.google.android.gms:id/account_name", bounds=(120, 900, 900, 980)),
        _el("Account B", rid="com.google.android.gms:id/account_name", bounds=(120, 1020, 900, 1100)),
        _el("Continue", rid="com.google.android.gms:id/continue_button", bounds=(120, 1600, 960, 1720), clickable=True),
    ]
    assert _is_google_consent_screen(els, GMS_PACKAGE) is False


def test_rt024_two_account_picker_with_continue_picks_exact_row_never_continue_as_other(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _GooglePhone(accounts_u11=["other.clips@gmail.com", "une.clips@gmail.com"])
    tricky_picker = [
        _el("Sign in to TikTok with Google", rid="com.google.android.gms:id/title"),
        _el("other.clips@gmail.com", rid="com.google.android.gms:id/account_name", bounds=(120, 900, 900, 980), clickable=True),
        _el("une.clips@gmail.com", rid="com.google.android.gms:id/account_name", bounds=(120, 1020, 900, 1100), clickable=True),
        _el("Continue as Other", rid="com.google.android.gms:id/continue_button", bounds=(120, 1600, 960, 1720), clickable=True),
    ]
    states = {
        "choice": "tiktok_login_choice.xml",
        "picker": tricky_picker,
        "profile": [
            _el("", desc="Profile menu", bounds=(950, 130, 1050, 230), clickable=True),
            _el("@une_correct", bounds=(120, 500, 600, 580)),
            _el("Edit profile", bounds=(120, 680, 520, 780), clickable=True),
        ],
    }
    scr = _StateScreen("choice", states, phone)

    def on_tap(lbl: str, _e: Element, s: _StateScreen) -> None:
        if s.state == "choice" and "google" in lbl.lower():
            s.state = "picker"
            phone._fore = GMS_PACKAGE
        elif s.state == "picker":
            assert lbl == "une.clips@gmail.com", f"must pick exact expected row, never {lbl!r}"
            s.state = "profile"
            phone._fore = TIKTOK_PKG

    scr.set_transitions(on_tap=on_tap)
    res = TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).login_account(
        "une.clips@gmail.com", None, method="google", expected_handle="une_correct"
    )
    assert res.ok and res.logged_in and res.handle == "@une_correct"
    assert "Continue as Other" not in scr.taps


def test_rt024_consent_branch_requires_exact_single_email_match(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    # Force _is_google_chooser_screen=False and _is_google_consent_screen=True to test defense-in-depth inside branch 3!
    monkeypatch.setattr(tiktok_login_mod, "_is_google_chooser_screen", lambda *a, **k: False)
    monkeypatch.setattr(tiktok_login_mod, "_is_google_consent_screen", lambda *a, **k: True)
    phone = _GooglePhone(accounts_u11=["other.clips@gmail.com", "une.clips@gmail.com"])
    two_email_consent = [
        _el("Sign in to TikTok with Google", rid="com.google.android.gms:id/title"),
        _el("other.clips@gmail.com", bounds=(120, 900, 900, 980)),
        _el("une.clips@gmail.com", bounds=(120, 1020, 900, 1100)),
        _el("Continue", rid="com.google.android.gms:id/continue_button", bounds=(120, 1600, 960, 1720), clickable=True),
    ]
    scr = _StateScreen("choice", {"choice": "tiktok_login_choice.xml", "consent": two_email_consent}, phone)
    scr.set_transitions(
        on_tap=lambda lbl, _e, s: (setattr(s, "state", "consent"), setattr(phone, "_fore", GMS_PACKAGE))
        if s.state == "choice" and "google" in lbl.lower()
        else None
    )
    with pytest.raises(NeedsHuman, match="wrong account"):
        TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).login_account("une.clips@gmail.com", None, method="google")
    assert "Continue" not in scr.taps


# ================================================================================================
# RT-025 (CRITICAL): Bidirectional tiktok.py parity, Welcome back, _read_handle, @2131829834
# ================================================================================================

def test_rt025_google_login_handles_welcome_back_after_profile_tap_in_slotswap(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _GooglePhone(accounts_u11=["other.clips@gmail.com", "une.clips@gmail.com"])
    feed_els = [
        _el("For You", bounds=(500, 120, 680, 180)),
        _el("Following", bounds=(300, 120, 480, 180)),
        _el("", desc="Profile", rid="com.zhiliaoapp.musically:id/ose", bounds=(864, 2193, 1080, 2340), clickable=True),
    ]
    profile_els = [
        _el("", desc="Profile menu", bounds=(954, 132, 1056, 240), clickable=True),
        _el("@une_restored", bounds=(120, 500, 600, 580)),
        _el("Edit profile", bounds=(120, 680, 520, 780), clickable=True),
        _el("Followers", bounds=(380, 820, 580, 880)),
    ]
    lag = {"n": 2}

    def post_prof(_s: _StateScreen) -> list[Element]:
        if lag["n"] > 0:
            lag["n"] -= 1
            return feed_els
        return profile_els

    states = {
        "guest_feed": feed_els,
        "wb": "tiktok_welcome_back.xml",
        "choice": "tiktok_login_choice.xml",
        "chooser": "tiktok_gms_chooser_two_accounts.xml",
        "feed": feed_els,
        "post_prof": post_prof,
    }
    scr = _StateScreen("guest_feed", states, phone)

    def on_tap(lbl: str, _e: Element, s: _StateScreen) -> None:
        if s.state == "guest_feed" and lbl == "Profile":
            s.state = "wb"
        elif s.state == "wb":
            assert lbl == "Add another account", f"must never tap {lbl!r} on Welcome back"
            s.state = "choice"
        elif s.state == "choice" and "google" in lbl.lower():
            s.state = "chooser"
            phone._fore = GMS_PACKAGE
        elif s.state == "chooser" and lbl == "une.clips@gmail.com":
            s.state = "feed"
            phone._fore = TIKTOK_PKG
        elif s.state == "feed" and lbl == "Profile":
            s.state = "post_prof"

    scr.set_transitions(on_tap=on_tap)
    res = TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).login_account(
        "une.clips@gmail.com", None, method="google", expected_handle="une_restored"
    )
    assert res.ok and res.logged_in and res.handle == "@une_restored"
    assert "Log in" not in scr.taps


def test_rt025_read_handle_waits_past_for_you_following_false_match(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _GooglePhone()
    feed_els = [
        _el("For You", bounds=(500, 120, 680, 180)),
        _el("Following", bounds=(300, 120, 480, 180)),
        _el("@wrong_feed_author", bounds=(60, 1500, 400, 1560)),
        _el("", desc="Profile", rid="com.zhiliaoapp.musically:id/ose", bounds=(864, 2193, 1080, 2340), clickable=True),
    ]
    prof_els = [
        _el("", desc="Profile menu", bounds=(954, 132, 1056, 240), clickable=True),
        _el("@real_own_handle", bounds=(120, 500, 600, 580)),
        _el("Edit profile", bounds=(120, 680, 520, 780), clickable=True),
    ]
    polls = {"lag": 2}

    def dyn(_s: _StateScreen) -> list[Element]:
        if polls["lag"] > 0:
            polls["lag"] -= 1
            return feed_els
        return prof_els

    scr = _StateScreen("feed", {"feed": feed_els, "prof": dyn}, phone)
    scr.set_transitions(on_tap=lambda lbl, _e, s: setattr(s, "state", "prof") if lbl == "Profile" else None)
    tt = TikTokLogin(phone, scr, None, user=11)
    assert tt._read_handle() == "@real_own_handle"


def test_rt025_login_account_rejects_welcome_back_missing_add_never_taps_log_in(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _GooglePhone()
    feed_els = [
        _el("For You", bounds=(500, 120, 680, 180)),
        _el("", desc="Profile", rid="com.zhiliaoapp.musically:id/ose", bounds=(864, 2193, 1080, 2340), clickable=True),
    ]
    wb_no_add = [
        _el("Welcome back", bounds=(120, 400, 900, 480)),
        _el("@other_cached_acct", bounds=(120, 520, 900, 580)),
        _el("Log in", bounds=(120, 700, 900, 800), clickable=True),
    ]
    scr = _StateScreen("feed", {"feed": feed_els, "wb": wb_no_add}, phone)
    scr.set_transitions(on_tap=lambda lbl, _e, s: setattr(s, "state", "wb") if lbl == "Profile" else None)
    with pytest.raises(NeedsHuman):
        TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).login_account(
            "une@devloop.store", Secret("pw123"), expected_handle="expected_brand", method="email"
        )
    assert "Log in" not in scr.taps


def test_rt025_login_account_ignores_android_resource_id_handle_2131829834(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _GooglePhone()
    prof_with_resid = [
        _el("", desc="Profile menu", bounds=(954, 132, 1056, 240), clickable=True),
        _el("@2131829834", bounds=(120, 300, 500, 360)),
        _el("@expected_real", bounds=(120, 500, 600, 580)),
        _el("Edit profile", bounds=(120, 680, 520, 780), clickable=True),
    ]
    scr = _StateScreen("prof", {"prof": prof_with_resid}, phone)
    res = TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).login_account(
        "une@devloop.store", Secret("pw123"), expected_handle="expected_real", method="email"
    )
    assert res.ok and res.logged_in
    assert res.handle == "@expected_real"


def test_rt025_dead_code_removed_from_tiktok_login() -> None:
    assert not hasattr(tiktok_login_mod, "GOOGLE_SIGNIN_INTRO")
    assert not hasattr(tiktok_login_mod, "GmailCodeReader")
    assert not hasattr(TikTokLogin, "_tap_desc")
    assert not hasattr(TikTokLogin, "_wait_signature")


# ================================================================================================
# RT-026 (CRITICAL): read_app_handle_readonly swallows CAPTCHA/pw/2FA; IG saved chooser bugs
# ================================================================================================

@pytest.mark.parametrize("kind", ["captcha", "password", "2fa", "checkpoint", "suspended", "phone_number", "locked"])
def test_rt026_read_app_handle_readonly_reraises_non_logged_out_stops(monkeypatch, kind: str) -> None:
    monkeypatch.setattr(
        "robotapp.account_guard._open_for_identity_check",
        lambda *a, **k: (_ for _ in ()).throw(NonRecoverableStop(f"hit {kind}", scope="brand", kind=kind)),
    )
    with pytest.raises(NonRecoverableStop) as caught:
        read_app_handle_readonly(
            FakePhone(guard=fake_swap_guard()),
            FakeScreen(),
            platform="tiktok",
            user=11,
            expected_handle="brandtt",
            sleep=lambda _s: None,
        )
    assert caught.value.kind == kind


def test_rt026_read_app_handle_readonly_reraises_plain_needs_human_during_identity_read(monkeypatch) -> None:
    monkeypatch.setattr("robotapp.account_guard._open_for_identity_check", lambda *a, **k: True)
    monkeypatch.setattr(
        "robotapp.account_guard._read_on_screen_identity",
        lambda *a, **k: (_ for _ in ()).throw(NeedsHuman("checkpoint challenge")),
    )
    with pytest.raises(NeedsHuman, match="checkpoint"):
        read_app_handle_readonly(
            FakePhone(guard=fake_swap_guard()),
            FakeScreen(),
            platform="instagram",
            user=11,
            expected_handle="brandig",
            sleep=lambda _s: None,
        )


def test_rt026_read_app_handle_readonly_returns_none_on_youtube_logged_out(monkeypatch) -> None:
    monkeypatch.setattr("robotapp.account_guard._open_for_identity_check", lambda *a, **k: True)
    monkeypatch.setattr(
        "robotapp.account_guard._read_on_screen_identity",
        lambda *a, **k: (_ for _ in ()).throw(NonRecoverableStop("youtube signed out", scope="brand", kind="logged_out")),
    )
    handle, chan = read_app_handle_readonly(
        FakePhone(guard=fake_swap_guard()),
        FakeScreen(),
        platform="youtube",
        user=11,
        expected_handle="brandyt",
        sleep=lambda _s: None,
    )
    assert (handle, chan) == (None, None)


def test_rt026_ig_readonly_identity_check_never_taps_saved_profile_chooser_continue(monkeypatch, tmp_path: Path) -> None:
    fake_t = [100.0]

    def _sleep(sec: float) -> None:
        fake_t[0] += max(sec, 1.0)

    monkeypatch.setattr("time.sleep", _sleep)
    monkeypatch.setattr("time.monotonic", lambda: fake_t[0])
    chooser_els = [
        _el("brandig", bounds=(200, 1200, 800, 1280)),
        _el("Continue", bounds=(100, 1400, 980, 1520), clickable=True),
        _el("Use another profile", bounds=(200, 1600, 800, 1680), clickable=True),
        _el("Create new account", bounds=(100, 2000, 980, 2120), clickable=True),
    ]

    class _NonFakePhone:
        serial = "test-ser"

        def fore_app(self):
            return (INSTAGRAM_PKG, "")

        def focused_window(self):
            return ""

        def force_stop(self, pkg, user=0):
            pass

        def start_app(self, pkg, user=0):
            pass

        def shell(self, cmd, timeout=30.0):
            return ""

    class _ChooserScreen(FakeScreen):
        def __init__(self) -> None:
            super().__init__(chooser_els)

        def size(self):
            return (1080, 2400)

    screen = _ChooserScreen()
    phone = _NonFakePhone()
    monkeypatch.setattr("robotapp.post.base.wake_if_asleep", lambda *_a, **_k: None)
    monkeypatch.setattr("robotapp.post.permissions.grant_all", lambda *_a, **_k: None)
    monkeypatch.setattr("robotapp.post.instagram.detach_screen", lambda _s: None)
    monkeypatch.setattr("robotapp.post.instagram.ensure_input_driver_started", lambda _s: None)

    handle, _ = read_app_handle_readonly(
        phone,
        screen,
        platform="instagram",
        user=11,
        expected_handle="brandig",
        sleep=lambda _s: None,
    )
    assert handle is None
    assert "Continue" not in screen.taps


def test_rt026_ig_saved_profile_chooser_rejects_empty_cands_and_substring_match(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    j = Journal(tmp_path / "j.db")
    try:
        # 1. Empty candidates (no visible handle text) -> MUST NOT tap Continue!
        empty_els = [
            _el("Continue", bounds=(100, 1400, 980, 1520), clickable=True),
            _el("Use another profile", bounds=(200, 1600, 800, 1680), clickable=True),
            _el("Meta"),
        ]
        scr1 = FakeScreen(empty_els)
        p1 = InstagramPoster(FakePhone(guard=fake_swap_guard()), scr1, j, "ig-empty")
        p1._expect_handle = "@clips"
        with pytest.raises(NonRecoverableStop) as caught1:
            p1._handle_saved_profile_chooser(empty_els)
        assert caught1.value.kind == "logged_out"
        assert "Continue" not in scr1.taps

        # 2. Substring match ("clips" inside "otherclips99") -> MUST NOT tap Continue!
        sub_els = [
            _el("otherclips99", bounds=(200, 1200, 800, 1280)),
            _el("Continue", bounds=(100, 1400, 980, 1520), clickable=True),
            _el("Use another profile", bounds=(200, 1600, 800, 1680), clickable=True),
        ]
        scr2 = FakeScreen(sub_els)
        p2 = InstagramPoster(FakePhone(guard=fake_swap_guard()), scr2, j, "ig-sub")
        p2._expect_handle = "@clips"
        with pytest.raises(NonRecoverableStop) as caught2:
            p2._handle_saved_profile_chooser(sub_els)
        assert caught2.value.kind == "logged_out"
        assert "Continue" not in scr2.taps
    finally:
        j.close()


# ================================================================================================
# RT-027 (CRITICAL): Broad except Exception blocks swallow fatal stops
# ================================================================================================

@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda: OutsideWindow("window closed"),
        lambda: LockHeld("lock busy"),
        lambda: AdbLinkLostError("adb", 1, "link lost"),
        lambda: NonRecoverableStop("phone overheat 46.5 C", scope="phone", kind="thermal"),
    ],
)
def test_rt027_slot_swap_step_d_and_step_f_reraise_fatal_stops(monkeypatch, tmp_path: Path, exc_factory) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    bdir = tmp_path / "brands"
    brand_id = "66666666666666666666666666666666"
    doc = _make_brand(brand_id, name="FatalBrand", user=11, route="gmail")
    brand_files.save_brand_file(doc, bdir)
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    journal = Journal(settings.db_path)
    chameleon = _FakeChameleon(email_passwords={"acct:brandmain@gmail.com": "GmailSecret!1"})
    try:
        # Step D fatal stop
        monkeypatch.setattr("robotapp.slot_swap.account_in_space", lambda *_a: False)

        class _FatalGoogle:
            def __init__(self, *a, **k) -> None: ...
            def add_account(self, *a, **k):
                raise exc_factory()

        with pytest.raises(type(exc_factory())):
            run_swap_job(
                {"job_id": "swap_fatal_d", "brand_id": brand_id, "user": 11},
                phone=FakePhone(guard=fake_swap_guard()),
                screen=FakeScreen(),
                settings=settings,
                journal=journal,
                chameleon=chameleon,
                brands_dir=bdir,
                requested_apps=("youtube",),
                sleep=lambda _s: None,
                read_handle_fn=lambda *_a, **_k: (None, None),
                google_cls=_FatalGoogle,  # type: ignore[arg-type]
            )

        # Step F fatal stop
        monkeypatch.setattr("robotapp.slot_swap.account_in_space", lambda *_a: True)

        class _FatalTT:
            def __init__(self, *a, **k) -> None: ...
            def login_account(self, *a, **k):
                raise exc_factory()

        with pytest.raises(type(exc_factory())):
            run_swap_job(
                {"job_id": "swap_fatal_f", "brand_id": brand_id, "user": 11},
                phone=FakePhone(guard=fake_swap_guard()),
                screen=FakeScreen(),
                settings=settings,
                journal=journal,
                chameleon=chameleon,
                brands_dir=bdir,
                requested_apps=("tiktok",),
                sleep=lambda _s: None,
                read_handle_fn=lambda *_a, **_k: (None, None),
                tiktok_cls=_FatalTT,  # type: ignore[arg-type]
            )
    finally:
        journal.close()


def test_rt027_account_guard_check_user_and_open_reraise_fatal_stops() -> None:
    class _LinkLostPhone(AdbPhone):
        def __init__(self) -> None:
            pass

        def shell(self, cmd: str, timeout: float = 30.0) -> str:
            raise AdbLinkLostError(cmd, 1, "transport dead")

    with pytest.raises(AdbLinkLostError):
        _check_active_android_user(_LinkLostPhone(), 11)

    class _WindowClosedPhone:
        def fore_app(self):
            raise OutsideWindow("05:30 cutoff")

        def force_stop(self, *a, **k):
            pass

        def start_app(self, *a, **k):
            pass

    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr("robotapp.spaces.wake_screen_stealth", lambda *a, **k: None)
        monkeypatch.setattr("robotapp.post.permissions.grant_all", lambda *a, **k: None)
        with pytest.raises(OutsideWindow):
            _open_for_identity_check(
                _WindowClosedPhone(),
                FakeScreen(),
                object(),
                platform="tiktok",
                package=TIKTOK_PKG,
                user=11,
                sleep=lambda _s: None,
            )
    finally:
        monkeypatch.undo()


@pytest.mark.parametrize("platform", ["tiktok", "instagram"])
@pytest.mark.parametrize("exc_cls", [OutsideWindow, LockHeld, AdbLinkLostError])
def test_rt027_tiktok_and_instagram_warmup_run_reraise_fatal_stops(platform: str, exc_cls: type[Exception]) -> None:
    handle = "vtubersclips70" if platform == "tiktok" else "horalixscripts8"
    spec = WarmupSpec.from_json({
        "proto": 1,
        "job_id": f"fatal-{platform}",
        "brand": "vtubers Clips",
        "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11,
        "proxy_id": "dbe4201d-8721-48e2-8488-e1c09ab59f3a",
        "profile_id": f"prof-{platform}",
        "platform": platform,
        "account_handle": handle,
        "day_index": 1,
        "targets": {"watch_time_s": 10},
        "test_mode": True,
    })
    phone = FakePhone(guard=fake_warmup_guard())
    phone.switch_user(11)
    screen = FakeWarmupScreen(spec)
    driver = WarmupSessionDriver(spec, phone, screen, lambda _e: None, sleep=lambda _s: None)
    worker = (TikTokWarmup if platform == "tiktok" else InstagramWarmup)(driver)

    def _boom():
        if exc_cls is AdbLinkLostError:
            raise AdbLinkLostError("cmd", 1, "lost")
        raise exc_cls("fatal")

    worker.poster._open = _boom  # type: ignore[method-assign]
    with pytest.raises(exc_cls):
        worker.run()


# ================================================================================================
# RT-028 (CRITICAL): OCR lookalike folding, IG bare OCR outside title bar, YT 60% scan
# ================================================================================================

@pytest.mark.parametrize(
    ("observed", "expected"),
    [
        ("@brand_o", "brand_0"),
        ("@brand1", "brandl"),
        ("@brandi", "brandl"),
        ("@brand5", "brands"),
        ("@brand8", "brandb"),
        ("@vtubersc1ips7o", "vtubersclips70"),
    ],
)
def test_rt028_probe_ocr_rejects_lookalike_folding_and_never_fabricates(observed: str, expected: str) -> None:
    els = [_el(observed, bounds=(40, 120, 500, 180))]
    assert _match_ocr_handle_in_header(els, height=2400, max_y_frac=0.25, expected_handle=expected) is None


def test_rt028_probe_ocr_exact_match_returns_observed_token() -> None:
    els = [_el("@Brand_0", rid="vision:ocr", bounds=(40, 120, 500, 180))]
    out = _match_ocr_handle_in_header(els, height=2400, max_y_frac=0.25, expected_handle="brand_0")
    assert out == "@Brand_0"


def test_rt028_ig_ocr_disallows_bare_handle_outside_title_bar(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    # Profile page hydrated without action_bar_title; OCR only sees bare handle word in BIO at y=450 (~19% height)
    tree_els = [
        _el("Edit profile", bounds=(100, 800, 500, 880)),
        _el("Followers", bounds=(520, 420, 720, 480)),
    ]
    ocr_els = [
        _el("Visit brandig daily for clips", bounds=(40, 450, 900, 510)),
    ]

    class _FakeIGScreen:
        def size(self):
            return (1080, 2400)

        def elements(self, *, force_ocr: bool = False):
            return ocr_els if force_ocr else tree_els

    class _FakePoster:
        def _tap_nav(self, _label: str) -> bool:
            return True

    from types import SimpleNamespace

    worker = SimpleNamespace(
        poster=_FakePoster(),
        driver=SimpleNamespace(sleep=lambda _s: None, check_environment=lambda _e=None: None),
        screen=_FakeIGScreen(),
    )
    handle, _, _ = _read_instagram_identity_only(worker, expected_handle="brandig")
    assert handle is None


def test_rt028_youtube_robust_extract_fails_closed_when_extract_youtube_handle_returns_none(monkeypatch) -> None:
    monkeypatch.setattr("robotapp.warmup.youtube.extract_youtube_handle", lambda _e, _h=2400: None)
    # A video card in top 60% mentions @brandyt, but extract_youtube_handle returned None -> MUST fail closed!
    els = [_el("Watch @brandyt highlights!", bounds=(40, 1100, 900, 1200))]
    assert _extract_youtube_handle_robust(els, 2400, expected_handle="brandyt") is None


def test_rt028_tiktok_poster_strict_ocr_rejects_lookalike_folding(monkeypatch) -> None:
    from robotapp import leakcheck

    poster = TikTokPoster.__new__(TikTokPoster)
    monkeypatch.setattr(poster, "_handle_from_tree", lambda: None, raising=False)
    poster.screen = None
    monkeypatch.setattr(leakcheck, "_ocr_trace_text", lambda _s: "Continue editing @gtwogchanne1c1ips")
    # Strict OCR used by account_guard MUST reject 1->l folding!
    assert poster._handle("gtwogchannelclips", strict_ocr=True) is None


# ================================================================================================
# RT-029 (HIGH): Partial --app slot swap must never report state="ready"
# ================================================================================================

def test_rt029_partial_requested_apps_never_reports_ready_to_bridge(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    bdir = tmp_path / "brands"
    brand_id = "77777777777777777777777777777777"
    doc = _make_brand(brand_id, name="ThreeAppBrand", user=11, route="gmail", tt_handle="t3", ig_handle="i3", yt_handle="y3")
    brand_files.save_brand_file(doc, bdir)

    srv = _FakeBridgeServer(token="tok")
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    journal = Journal(settings.db_path)
    bridge = BridgeClient(srv.url, "tok", outbox_path=settings.bridge_outbox_path)
    try:
        outcome = run_swap_job(
            {"job_id": "swap_partial_1", "brand_id": brand_id, "user": 11},
            phone=FakePhone(guard=fake_swap_guard()),
            screen=FakeScreen(),
            settings=settings,
            journal=journal,
            bridge=bridge,
            brands_dir=bdir,
            requested_apps=("tiktok",),
            sleep=lambda _s: None,
            read_handle_fn=lambda *_a, **_k: ("@t3", None),
        )
        assert outcome.state != "ready"
        assert outcome.state == "running"
        assert all(u[1]["state"] != "ready" for u in srv.job_updates)
    finally:
        journal.close()
        srv.close()


# ================================================================================================
# RT-030 (HIGH): dry-run bridge isolation + mid-job OutsideWindow/AdbLinkLost requeue
# ================================================================================================

def test_rt030_dry_run_preflight_failure_never_mutates_bridge_or_writes_outbox(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    srv = _FakeBridgeServer(token="tok")
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    journal = Journal(settings.db_path)
    bridge = BridgeClient(srv.url, "tok", outbox_path=settings.bridge_outbox_path)
    try:
        # Missing brand file + dry_run=True -> MUST NOT update live bridge job to "failed"!
        out = run_swap_job(
            {"job_id": "swap_dry_invalid", "brand_id": "deadbeefdeadbeefdeadbeefdeadbeef", "user": 11},
            phone=FakePhone(guard=fake_swap_guard()),
            screen=FakeScreen(),
            settings=settings,
            journal=journal,
            bridge=bridge,
            brands_dir=tmp_path / "empty_brands",
            dry_run=True,
            report_to_bridge=True,
            sleep=lambda _s: None,
        )
        assert out.state == "failed"
        assert srv.job_updates == []
        assert srv.events == []
        assert bridge.outbox_count() == 0
    finally:
        journal.close()
        srv.close()


def test_rt030_dry_run_valid_swap_never_posts_phone_events(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    bdir = tmp_path / "brands"
    brand_id = "88888888888888888888888888888888"
    doc = _make_brand(brand_id, name="DryBrand", user=11, route="gmail", tt_handle="dtt", ig_handle="dig", yt_handle="dyt")
    brand_files.save_brand_file(doc, bdir)

    srv = _FakeBridgeServer(token="tok")
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    journal = Journal(settings.db_path)
    bridge = BridgeClient(srv.url, "tok", outbox_path=settings.bridge_outbox_path)
    handles = {"youtube": "@dyt", "tiktok": "@dtt", "instagram": "@dig"}
    try:
        out = run_swap_job(
            {"job_id": "swap_dry_ok", "brand_id": brand_id, "user": 11},
            phone=FakePhone(guard=fake_swap_guard()),
            screen=FakeScreen(),
            settings=settings,
            journal=journal,
            bridge=bridge,
            brands_dir=bdir,
            dry_run=True,
            report_to_bridge=True,
            sleep=lambda _s: None,
            read_handle_fn=lambda _p, _s, *, platform, **_k: (handles[platform], None),
        )
        assert out.dry_run is True
        assert srv.job_updates == []
        assert srv.events == []
        assert bridge.outbox_count() == 0
    finally:
        journal.close()
        srv.close()


def test_rt030_mid_job_outside_window_requeues_bridge_job_instead_of_stranding_running(monkeypatch, tmp_path: Path) -> None:
    calls = {"n": 0}

    def _window_closes_mid_job(_now=None) -> bool:
        calls["n"] += 1
        # Call 1: top of run_swap_job (True); Call 2: before youtube (True); Call 3: before tiktok (False -> OutsideWindow!)
        return calls["n"] <= 2

    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", _window_closes_mid_job)
    bdir = tmp_path / "brands"
    brand_id = "12121212121212121212121212121212"
    doc = _make_brand(brand_id, name="WindowBrand", user=11, route="gmail", yt_handle="wyt")
    brand_files.save_brand_file(doc, bdir)

    srv = _FakeBridgeServer(token="tok")
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    journal = Journal(settings.db_path)
    bridge = BridgeClient(srv.url, "tok", outbox_path=settings.bridge_outbox_path)
    try:
        with pytest.raises(OutsideWindow):
            run_swap_job(
                {"job_id": "swap_win_1", "brand_id": brand_id, "user": 11},
                phone=FakePhone(guard=fake_swap_guard()),
                screen=FakeScreen(),
                settings=settings,
                journal=journal,
                bridge=bridge,
                brands_dir=bdir,
                sleep=lambda _s: None,
                read_handle_fn=lambda *_a, **_k: ("@wyt", None),
            )
        assert srv.job_updates[-1] == (
            "swap_win_1",
            {"state": "queued", "app": None, "detail": "deferred_outside_window", "handle": None},
        )
    finally:
        journal.close()
        srv.close()


def test_rt030_mid_job_adb_link_lost_requeues_bridge_job(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    bdir = tmp_path / "brands"
    brand_id = "13131313131313131313131313131313"
    doc = _make_brand(brand_id, name="AdbBrand", user=11, route="gmail")
    brand_files.save_brand_file(doc, bdir)

    srv = _FakeBridgeServer(token="tok")
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    journal = Journal(settings.db_path)
    bridge = BridgeClient(srv.url, "tok", outbox_path=settings.bridge_outbox_path)
    try:
        with pytest.raises(AdbLinkLostError):
            run_swap_job(
                {"job_id": "swap_adb_1", "brand_id": brand_id, "user": 11},
                phone=FakePhone(guard=fake_swap_guard()),
                screen=FakeScreen(),
                settings=settings,
                journal=journal,
                bridge=bridge,
                brands_dir=bdir,
                sleep=lambda _s: None,
                read_handle_fn=lambda *_a, **_k: (_ for _ in ()).throw(AdbLinkLostError("shell", 1, "dead")),
            )
        assert srv.job_updates[-1][0] == "swap_adb_1"
        assert srv.job_updates[-1][1]["state"] == "queued"
    finally:
        journal.close()
        srv.close()


# ================================================================================================
# RT-031 (HIGH): Step G always calls reader(); IG Home @ shortcut; YT _sheet_handle inactive rows
# ================================================================================================

def test_rt031_slot_swap_step_g_always_calls_reader_even_when_res_handle_matches(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    monkeypatch.setattr("robotapp.slot_swap.account_in_space", lambda *_a: True)
    bdir = tmp_path / "brands"
    brand_id = "14141414141414141414141414141414"
    doc = _make_brand(brand_id, name="StepGBrand", user=11, route="gmail", tt_handle="realtt")
    brand_files.save_brand_file(doc, bdir)

    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    journal = Journal(settings.db_path)
    reader_calls = {"n": 0}

    def _reader(*_a: Any, **_k: Any) -> tuple[str | None, str | None]:
        reader_calls["n"] += 1
        # Step A sees None, Step G sees WRONG account on screen despite login_account claiming @realtt!
        return (None, None) if reader_calls["n"] == 1 else ("@wrong_on_screen", None)

    class _LyingTT:
        def __init__(self, *a, **k) -> None: ...
        def login_account(self, email, secret, pkg, **_kw):
            return AccountResult(True, "switch", "tiktok", 11, email, True, False, "done", handle="@realtt")

    try:
        outcome = run_swap_job(
            {"job_id": "swap_stepg", "brand_id": brand_id, "user": 11},
            phone=FakePhone(guard=fake_swap_guard()),
            screen=FakeScreen(),
            settings=settings,
            journal=journal,
            brands_dir=bdir,
            requested_apps=("tiktok",),
            sleep=lambda _s: None,
            read_handle_fn=_reader,
            tiktok_cls=_LyingTT,  # type: ignore[arg-type]
        )
        assert reader_calls["n"] == 2
        assert outcome.state == "needs_you"
        assert outcome.detail.startswith("wrong_account")
    finally:
        journal.close()


def test_rt031_instagram_login_ignores_home_feed_at_mention_caption(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _GooglePhone(fore=INSTAGRAM_PKG)
    home_with_mention = [
        _el("Your story", bounds=(40, 260, 220, 320)),
        _el("", desc="Home", bounds=(0, 2240, 200, 2360), clickable=True),
        _el("", desc="Profile", bounds=(860, 2240, 1060, 2360), clickable=True),
        _el("@expected_ig", bounds=(40, 1500, 500, 1560)),  # caption mention on Home feed!
    ]
    scr = _StateScreen("home", {"home": home_with_mention}, phone)
    ig = InstagramLogin(phone, scr, None, user=11, incidents_dir=tmp_path)
    monkeypatch.setattr(ig, "_clean_launch", lambda _p: None)
    monkeypatch.setattr(ig, "_wait_launch", lambda *_a, **_k: home_with_mention)
    monkeypatch.setattr(ig, "_read_handle", lambda: "@actual_wrong_owner")

    with pytest.raises(RobotError, match="already has a logged-in session"):
        ig.login_account("u@devloop.store", Secret("pw123"), expected_handle="expected_ig", switch=False)


def test_rt031_youtube_sheet_handle_ignores_inactive_accounts_in_account_list() -> None:
    # Active header above account_list has NO @handle; inactive row inside account_list has @inactive_brand
    els_above = [
        _el("Accounts", rid="com.google.android.youtube:id/title", bounds=(180, 520, 800, 590)),
        _el("active@gmail.com", rid="com.google.android.youtube:id/email", bounds=(180, 600, 700, 650)),
        _el("", rid="com.google.android.youtube:id/account_list", bounds=(108, 667, 972, 1450)),
        _el("inactive@gmail.com", rid="com.google.android.youtube:id/email", bounds=(180, 820, 700, 890)),
        _el("@inactive_brand", rid="com.google.android.youtube:id/channel_handle", bounds=(357, 960, 828, 1010)),
    ]
    assert YouTubeAccount._sheet_handle(els_above) is None

    # Real fixture with an extra inactive account appended below Selected account
    real_sheet = list(load_xml_fixture(FIXTURES / "youtube_accounts_sheet.xml"))
    assert YouTubeAccount._sheet_handle(real_sheet) == "@vtubersclips90"

    # Active selected account without @handle + inactive account below WITH @handle -> MUST NOT return inactive handle!
    two_acct_sheet = [
        _el("Accounts", rid="com.google.android.youtube:id/title", bounds=(180, 558, 810, 631)),
        _el("", rid="com.google.android.youtube:id/account_list", bounds=(108, 667, 972, 1500)),
        _el("active@gmail.com", rid="com.google.android.youtube:id/email", bounds=(180, 769, 693, 868)),
        _el("", desc="Selected account: Active NoChannel,No subscribers", bounds=(108, 886, 972, 1100), clickable=True),
        _el("Active NoChannel", rid="com.google.android.youtube:id/name", bounds=(357, 894, 653, 959)),
        _el("", rid="com.google.android.youtube:id/selection_checkmark", bounds=(828, 894, 900, 1057)),
        _el("inactive@gmail.com", rid="com.google.android.youtube:id/email", bounds=(180, 1150, 693, 1230)),
        _el("@wrong_inactive", rid="com.google.android.youtube:id/channel_handle", bounds=(357, 1260, 828, 1310)),
    ]
    assert YouTubeAccount._sheet_handle(two_acct_sheet) != "@wrong_inactive"


# ================================================================================================
# RT-032 (HIGH): Substring email matching in Gmail inbox switcher & YouTube Accounts sheet
# ================================================================================================

def test_rt032_gmail_inbox_switcher_rejects_substring_email_match(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _GooglePhone(fore="com.google.android.gm")
    inbox_wrong = [
        _el(
            "",
            desc="Signed in as myclips@gmail.com Account and settings.",
            rid="com.google.android.gm:id/selected_account_disc_gmail",
            bounds=(900, 120, 1040, 260),
            clickable=True,
        ),
        _el("Search in mail", bounds=(180, 140, 820, 240)),
    ]
    picker_els = [
        _el("My Clips", desc="myclips@gmail.com", bounds=(120, 500, 900, 620), clickable=True),
        _el("clips@gmail.com", desc="clips@gmail.com", bounds=(120, 660, 900, 780), clickable=True),
    ]
    inbox_right = [
        _el(
            "",
            desc="Signed in as clips@gmail.com Account and settings.",
            rid="com.google.android.gm:id/selected_account_disc_gmail",
            bounds=(900, 120, 1040, 260),
            clickable=True,
        ),
    ]
    scr = _StateScreen("wrong", {"wrong": inbox_wrong, "picker": picker_els, "right": inbox_right}, phone)

    def on_tap(lbl: str, e: Element, s: _StateScreen) -> None:
        if s.state == "wrong" and "myclips@gmail.com" in lbl:
            s.state = "picker"
        elif s.state == "picker":
            assert "myclips@gmail.com" not in (e.text + " " + e.desc).lower(), "must never tap substring myclips@gmail.com"
            if (e.text or "").strip().lower() == "clips@gmail.com":
                s.state = "right"

    scr.set_transitions(on_tap=on_tap)
    sync_gmail_inbox(phone, scr, 11, email="clips@gmail.com", pull_refresh=False, sleep=lambda _s: None)
    assert scr.state == "right"


def test_rt032_youtube_find_email_in_sheet_rejects_substring_email_match(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _GooglePhone()
    sheet_els = [
        _el("", rid="com.google.android.youtube:id/account_list", bounds=(108, 667, 972, 1252)),
        _el("Other", desc="myclips@gmail.com", bounds=(180, 820, 700, 900), clickable=True),
        _el("Target", desc="Account clips@gmail.com", bounds=(180, 940, 700, 1020), clickable=True),
    ]
    scr = _StateScreen("sheet", {"sheet": sheet_els}, phone)
    yt = YouTubeAccount(phone, scr)
    found = yt._find_email_in_sheet("clips@gmail.com", 11)
    assert found is not None
    assert found.text == "Target"


# ================================================================================================
# RT-033 (HIGH): TikTok Google Stage 3 dry-run, password/phone walls, stale For You, expected_handle
# ================================================================================================

@pytest.mark.parametrize(
    ("name", "wall_els"),
    [
        ("password_form", [_el("Password", bounds=(120, 400, 900, 500)), _el("Forgot password?", bounds=(120, 600, 600, 680))]),
        ("phone_wall", [_el("Add your mobile number", bounds=(120, 400, 900, 500)), _el("US", bounds=(120, 600, 220, 680)), _el("+1", bounds=(240, 600, 340, 680))]),
    ],
)
def test_rt033_google_stage3_stops_on_password_and_phone_walls(monkeypatch, tmp_path: Path, name: str, wall_els: list[Element]) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _GooglePhone(accounts_u11=["une.clips@gmail.com"])
    states = {"choice": "tiktok_login_choice.xml", "chooser": "tiktok_gms_chooser_one_account.xml", "wall": wall_els}
    scr = _StateScreen("choice", states, phone)

    def on_tap(lbl: str, _e: Element, s: _StateScreen) -> None:
        if s.state == "choice" and "google" in lbl.lower():
            s.state = "chooser"
            phone._fore = GMS_PACKAGE
        elif s.state == "chooser" and lbl == "une.clips@gmail.com":
            s.state = "wall"
            phone._fore = TIKTOK_PKG

    scr.set_transitions(on_tap=on_tap)
    with pytest.raises(NeedsHuman) as caught:
        TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path / name).login_account("une.clips@gmail.com", None, method="google")
    msg = str(caught.value).lower()
    assert "unrecognized screen" not in msg, f"{name} stalled as unknown instead of immediate stop: {msg}"
    assert ("password" in msg) if "password" in name else ("phone" in msg)


def test_rt033_google_stage3_dry_run_never_taps_agree_or_returns_logged_in_on_for_you(monkeypatch, tmp_path: Path) -> None:
    fake_t = [100.0]

    def _sleep(sec: float) -> None:
        fake_t[0] += max(sec, 1.0)

    monkeypatch.setattr("time.sleep", _sleep)
    monkeypatch.setattr("time.monotonic", lambda: fake_t[0])
    phone = _GooglePhone(accounts_u11=["une.clips@gmail.com"])

    # Case A: Dialog with "Agree and continue" during dry_run before chooser -> MUST NOT tap it!
    popup_els = [_el("Terms update"), _el("Agree and continue", bounds=(120, 1200, 960, 1320), clickable=True)]
    scr1 = _StateScreen("choice", {"choice": "tiktok_login_choice.xml", "popup": popup_els}, phone)
    scr1.set_transitions(
        on_tap=lambda lbl, _e, s: setattr(s, "state", "popup") if s.state == "choice" and "google" in lbl.lower() else None
    )
    with pytest.raises(NeedsHuman):
        TikTokLogin(phone, scr1, None, user=11, incidents_dir=tmp_path / "a").login_account(
            "une.clips@gmail.com", None, dry_run=True, method="google"
        )
    assert "Agree and continue" not in scr1.taps

    # Case B: Stale/guest For You appears after Continue with Google during dry_run -> MUST NOT report logged_in=True!
    feed_els = [
        _el("For You", bounds=(500, 120, 680, 180)),
        _el("", desc="Profile", bounds=(864, 2193, 1080, 2340), clickable=True),
    ]
    scr2 = _StateScreen("choice", {"choice": "tiktok_login_choice.xml", "feed": feed_els}, phone)
    scr2.set_transitions(
        on_tap=lambda lbl, _e, s: setattr(s, "state", "feed") if s.state == "choice" and "google" in lbl.lower() else None
    )
    with pytest.raises(NeedsHuman):
        TikTokLogin(phone, scr2, None, user=11, incidents_dir=tmp_path / "b").login_account(
            "une.clips@gmail.com", None, dry_run=True, method="google"
        )
    assert "Profile" not in scr2.taps


def test_rt033_google_stage3_verifies_expected_handle_after_login(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("time.sleep", lambda _s: None)
    phone = _GooglePhone(accounts_u11=["une.clips@gmail.com"])
    states = {
        "choice": "tiktok_login_choice.xml",
        "chooser": "tiktok_gms_chooser_one_account.xml",
        "profile": [
            _el("", desc="Profile menu", bounds=(954, 132, 1056, 240), clickable=True),
            _el("@some_other_acct", bounds=(120, 500, 600, 580)),
            _el("Edit profile", bounds=(120, 680, 520, 780), clickable=True),
        ],
    }
    scr = _StateScreen("choice", states, phone)
    scr.set_transitions(
        on_tap=lambda lbl, _e, s: (
            (setattr(s, "state", "chooser"), setattr(phone, "_fore", GMS_PACKAGE))
            if s.state == "choice" and "google" in lbl.lower()
            else (setattr(s, "state", "profile"), setattr(phone, "_fore", TIKTOK_PKG))
            if s.state == "chooser" and lbl == "une.clips@gmail.com"
            else None
        )
    )
    with pytest.raises(NeedsHuman, match="expected @wanted_brand"):
        TikTokLogin(phone, scr, None, user=11, incidents_dir=tmp_path).login_account(
            "une.clips@gmail.com", None, method="google", expected_handle="wanted_brand"
        )


# ================================================================================================
# RT-034 (HIGH): resolve_expected_account fails closed when brand_id is given but file missing
# ================================================================================================

def test_rt034_resolve_expected_account_fails_closed_when_brand_file_missing(tmp_path: Path) -> None:
    res = resolve_expected_account(
        brand_id="missing_brand_id_1234567890abcdef",
        platform="tiktok",
        user=11,
        spec_handle="fallback_handle_must_not_pass",
        brands_dir=tmp_path / "no_brands",
    )
    assert res.ok is False
    assert res.reason == "brand_file_not_found"


# ================================================================================================
# RT-035 (HIGH): restore_screen_timeout argument order in slot_swap.py
# ================================================================================================

def test_rt035_restore_screen_timeout_passes_user_then_prev_timeout(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    bdir = tmp_path / "brands"
    brand_id = "15151515151515151515151515151515"
    doc = _make_brand(brand_id, name="TimeoutBrand", user=0, route="gmail", proxy_id=None, tt_handle="t0", ig_handle="", yt_handle="y0", ig_enabled=False)
    brand_files.save_brand_file(doc, bdir)

    restored_calls: list[tuple[int, str | None]] = []

    def _spy_restore(phone_arg: Any, user_id: int, previous_timeout: str | None) -> None:
        assert isinstance(user_id, int) and not isinstance(user_id, bool), f"bad user_id={user_id!r}"
        assert previous_timeout == "60000"
        restored_calls.append((user_id, previous_timeout))

    monkeypatch.setattr("robotapp.slot_swap.restore_screen_timeout", _spy_restore)
    monkeypatch.setattr("robotapp.slot_swap._prepare_space_for_brand", lambda *_a, **_k: (True, "", "60000"))
    monkeypatch.setattr("robotapp.slot_swap._check_thermal_and_battery", lambda *_a, **_k: (True, "", 35.0, 80))
    monkeypatch.setattr("robotapp.slot_swap._check_active_android_user", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr("robotapp.cli._cleanup_space", lambda *_a, **_k: None)

    class _RealLikePhone:
        serial = "ser-1"

        def prop(self, _k: str) -> str:
            return "ser-1"

    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    journal = Journal(settings.db_path)
    try:
        handles = {"youtube": "@y0", "tiktok": "@t0"}
        out = run_swap_job(
            {"job_id": "swap_to_1", "brand_id": brand_id, "user": 0},
            phone=_RealLikePhone(),
            screen=FakeScreen(),
            settings=settings,
            journal=journal,
            brands_dir=bdir,
            sleep=lambda _s: None,
            read_handle_fn=lambda _p, _s, *, platform, **_k: (handles[platform], None),
        )
        assert out.state == "ready"
        assert restored_calls == [(0, "60000")]

        restored_calls.clear()
        g_res = run_guard_check(
            brand_ref=brand_id,
            user=0,
            apps=("youtube", "tiktok"),
            phone=_RealLikePhone(),
            screen=FakeScreen(),
            settings=settings,
            brands_dir=bdir,
            sleep=lambda _s: None,
            read_handle_fn=lambda _p, _s, *, platform, **_k: (handles[platform], None),
        )
        assert len(g_res) == 2 and all(r.ok for r in g_res)
        assert restored_calls == [(0, "60000")]
    finally:
        journal.close()


# ================================================================================================
# RT-036 (HIGH): Gmail CAPTCHA stops once across all apps & honors google daily limits
# ================================================================================================

def test_rt036_gmail_captcha_stops_once_across_all_apps_and_records_google_stop(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    monkeypatch.setattr("robotapp.slot_swap.account_in_space", lambda *_a: False)
    bdir = tmp_path / "brands"
    brand_id = "16161616161616161616161616161616"
    doc = _make_brand(brand_id, name="CapGmailBrand", user=11, route="gmail")
    brand_files.save_brand_file(doc, bdir)

    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    journal = Journal(settings.db_path)
    chameleon = _FakeChameleon(email_passwords={"acct:brandmain@gmail.com": "GmailSecret!1"})
    google_attempts = {"n": 0}

    class _CaptchaGoogle:
        def __init__(self, *a, **k) -> None: ...
        def add_account(self, *a, **k):
            google_attempts["n"] += 1
            raise NeedsHuman("Google CAPTCHA challenge")

    try:
        out1 = run_swap_job(
            {"job_id": "swap_gcap_1", "brand_id": brand_id, "user": 11},
            phone=FakePhone(guard=fake_swap_guard()),
            screen=FakeScreen(),
            settings=settings,
            journal=journal,
            chameleon=chameleon,
            brands_dir=bdir,
            sleep=lambda _s: None,
            read_handle_fn=lambda *_a, **_k: (None, None),
            google_cls=_CaptchaGoogle,  # type: ignore[arg-type]
        )
        assert out1.state == "needs_you"
        assert google_attempts["n"] == 1, f"expected 1 Gmail add attempt, got {google_attempts['n']}"
        assert all(out1.apps[a].state == "needs_you" and out1.apps[a].detail.startswith("captcha") for a in SWAP_APP_ORDER)
        assert journal.account_tries_today("google", 11) == 1
        assert login_policy.has_open_captcha_stop(journal, platform="google", user=11, profile_id="acct:brandmain@gmail.com")

        # Second swap job MUST NOT retry GoogleLogin.add_account because google CAPTCHA stop is open!
        out2 = run_swap_job(
            {"job_id": "swap_gcap_2", "brand_id": brand_id, "user": 11},
            phone=FakePhone(guard=fake_swap_guard()),
            screen=FakeScreen(),
            settings=settings,
            journal=journal,
            chameleon=chameleon,
            brands_dir=bdir,
            sleep=lambda _s: None,
            read_handle_fn=lambda *_a, **_k: (None, None),
            google_cls=_CaptchaGoogle,  # type: ignore[arg-type]
        )
        assert out2.state == "needs_you"
        assert google_attempts["n"] == 1
    finally:
        journal.close()


def test_rt036_gmail_daily_limit_blocks_fourth_google_add(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    monkeypatch.setattr("robotapp.slot_swap.account_in_space", lambda *_a: False)
    bdir = tmp_path / "brands"
    brand_id = "17171717171717171717171717171717"
    doc = _make_brand(brand_id, name="LimGmailBrand", user=11, route="gmail")
    brand_files.save_brand_file(doc, bdir)

    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    journal = Journal(settings.db_path)
    for i in range(3):
        journal.start_job(f"prev-g-{i}", "account_login", payload={"platform": "google", "user": 11, "dry_run": False})
    chameleon = _FakeChameleon(email_passwords={"acct:brandmain@gmail.com": "GmailSecret!1"})

    class _BoomGoogle:
        def __init__(self, *a, **k) -> None: ...
        def add_account(self, *a, **k):
            raise AssertionError("must not call GoogleLogin.add_account past daily limit")

    try:
        out = run_swap_job(
            {"job_id": "swap_glim_1", "brand_id": brand_id, "user": 11},
            phone=FakePhone(guard=fake_swap_guard()),
            screen=FakeScreen(),
            settings=settings,
            journal=journal,
            chameleon=chameleon,
            brands_dir=bdir,
            sleep=lambda _s: None,
            read_handle_fn=lambda *_a, **_k: (None, None),
            google_cls=_BoomGoogle,  # type: ignore[arg-type]
        )
        assert out.state == "needs_you"
        assert out.detail.startswith("daily_login_limit")
    finally:
        journal.close()


# ================================================================================================
# RT-037 (MEDIUM): cmd_guard_check EXIT_NEEDS, reject bool user, Journal close, status.json
# ================================================================================================

def test_rt037_cmd_guard_check_exits_needs_on_non_recoverable_stop(monkeypatch, tmp_path: Path, capsys) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setattr("robotapp.config.Settings.load", classmethod(lambda cls: cls(data_dir=data_dir)))
    monkeypatch.setattr(cli, "require_window", lambda _m="post": None)
    monkeypatch.setattr(
        "robotapp.slot_swap.run_guard_check",
        lambda **_k: (_ for _ in ()).throw(NonRecoverableStop("phone too hot 45.2 C", scope="phone", kind="thermal")),
    )
    rc = cli.main(["--fake", "guard-check", "--brand", "vtubers", "--user", "11"])
    assert rc == cli.EXIT_NEEDS


def test_rt037_slot_swap_and_guard_check_reject_bool_user(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    bdir = tmp_path / "brands"
    brand_id = "18181818181818181818181818181818"
    doc = _make_brand(brand_id, name="BoolUserBrand", user=0, route="gmail", proxy_id=None)
    brand_files.save_brand_file(doc, bdir)

    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    journal = Journal(settings.db_path)
    try:
        out = run_swap_job(
            {"job_id": "swap_bool", "brand_id": brand_id, "user": False},
            phone=FakePhone(guard=fake_swap_guard()),
            screen=FakeScreen(),
            settings=settings,
            journal=journal,
            brands_dir=bdir,
            sleep=lambda _s: None,
        )
        assert out.state == "failed"
        assert "invalid phone slot user" in out.detail.lower()

        with pytest.raises(RobotError):
            run_guard_check(
                brand_ref=brand_id,
                user=False,  # type: ignore[arg-type]
                apps=("tiktok",),
                phone=FakePhone(guard=fake_swap_guard()),
                screen=FakeScreen(),
                settings=settings,
                brands_dir=bdir,
                sleep=lambda _s: None,
            )
    finally:
        journal.close()


def test_rt037_journal_closed_and_status_json_updated_during_swap_jobs(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("robotapp.slot_swap.swap_window_allowed", lambda _now=None: True)
    monkeypatch.setattr(cli, "require_window", lambda _m="post": None)
    data_dir = tmp_path / "data"
    srv = _FakeBridgeServer(token="tok")
    srv.queued_jobs = [{
        "job_id": "swap_st_1",
        "brand_id": "a3fbbea9b9fb493bb1473577aa94ad95",
        "user": 11,
        "state": "queued",
    }]

    status_snapshots: list[dict[str, Any]] = []
    closed_journals: list[bool] = []
    orig_journal_close = Journal.close

    def _spy_close(self: Journal) -> None:
        closed_journals.append(True)
        orig_journal_close(self)

    monkeypatch.setattr(Journal, "close", _spy_close)
    good_handles = {"youtube": "@vtubersclips90", "tiktok": "@vtubersclips70", "instagram": "@horalixscripts8"}

    def _spy_reader(_p: Any, _s: Any, *, platform: str, **_k: Any) -> tuple[str | None, str | None]:
        st_file = data_dir / "status.json"
        if st_file.is_file():
            status_snapshots.append(json.loads(st_file.read_text(encoding="utf-8")))
        return good_handles[platform], None

    monkeypatch.setattr("robotapp.slot_swap.read_app_handle_readonly", _spy_reader)
    monkeypatch.setattr(
        "robotapp.config.Settings.load",
        classmethod(lambda cls: cls(data_dir=data_dir, bridge_url=srv.url, bridge_token="tok")),
    )
    try:
        rc = cli.main(["--fake", "swap-jobs"])
        assert rc == cli.EXIT_OK
        assert any(s.get("state") == "running" and s.get("job") == "swap-jobs" for s in status_snapshots)
        final_status = json.loads((data_dir / "status.json").read_text(encoding="utf-8"))
        assert final_status["state"] == "idle"
        assert len(closed_journals) >= 1

        # Also check local --brand path closes Journal and updates status.json!
        status_snapshots.clear()
        closed_journals.clear()
        rc_local = cli.main(["--fake", "swap-jobs", "--brand", "vtubers", "--user", "11"])
        assert rc_local == cli.EXIT_OK
        assert any(s.get("state") == "running" and s.get("job") == "swap-jobs" for s in status_snapshots)
        assert json.loads((data_dir / "status.json").read_text(encoding="utf-8"))["state"] == "idle"
        assert len(closed_journals) >= 1
    finally:
        srv.close()


# ================================================================================================
# S11 Provenance: CapturedScreen must never synthesize fake YouTube @handle on modeled:you
# ================================================================================================

def test_s11_captured_screen_never_synthesizes_youtube_handle_on_modeled_you() -> None:
    res = CaseResult("s11_yt_seed_s11a", "youtube", "guard")
    scr = CapturedScreen(res, frames={}, clock=SimClock())
    scr.show("", "you")
    els = scr.elements()
    assert not any((e.text or "").strip().lower() == "@vtubersclips90" for e in els)
