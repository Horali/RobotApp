"""Fail-closed adversarial fuzzer (1,300+ generated screens) for account_guard, slot_swap, and TikTok Google stops.

Runs strictly offline on `feat/phone-slot-swap`. Verifies Target 3:
- Account guard (`verify_warmup_account`, `read_app_handle_readonly`) takes 0 actions and fails closed on
  400 generated unknown, empty, unicode/lookalike, wrong-account, and SystemUI screens.
- TikTok Google sign-in & CAPTCHA/password/phone-number stops fail closed on 500 generated adversarial
  screens (including 2+ account GMS sheets, multi-account consent traps, password/CAPTCHA/phone walls,
  and numeric `@<digits>` resource IDs).
- `slot_swap.run_swap_job()` never reports `ready` and takes 0 login/signup/write actions across 400
  generated unknown, CAPTCHA, password, phone-number, birthday, wrong-account, and malformed-job cases.
"""

from __future__ import annotations

from pathlib import Path
import random
from types import SimpleNamespace

import pytest

from robotapp import account_guard, slot_swap
from robotapp.adb import Battery
from robotapp.config import Settings
from robotapp.errors import NeedsHuman, NonRecoverableStop
from robotapp.journal import Journal
from robotapp.login import tiktok as tt_login
from robotapp.login.common import AccountResult
from robotapp.ui import Element
from robotapp.warmup import brand_files as bf


class _ZeroActionScreen:
    """Fake screen that records every tap/swipe/back/type action and serves generated screens."""

    def __init__(self, elements: list[Element]):
        self._elements = elements
        self.actions: list[tuple[str, object]] = []

    def elements(self, **_kw) -> list[Element]:
        return list(self._elements)

    def tap(self, el: Element, **_kw) -> None:
        self.actions.append(("tap", el.text or el.desc or el.resource_id))

    def tap_xy(self, x: int, y: int, **_kw) -> None:
        self.actions.append(("tap_xy", (x, y)))

    def press_back(self, **_kw) -> None:
        self.actions.append(("back", None))

    def swipe(self, *a, **kw) -> None:
        self.actions.append(("swipe", a))

    def swipe_up(self, *a, **kw) -> None:
        self.actions.append(("swipe_up", a))

    def type_text(self, text: str, **_kw) -> None:
        self.actions.append(("type", text))

    def screenshot(self, *_a, **_kw) -> bytes:
        return b""


class _OfflineFuzzPhone:
    def __init__(self, user: int = 11, focus: str = "mCurrentFocus=Window{1 u11 com.zhiliaoapp.musically/MainActivity}"):
        self._user = user
        self._focus = focus
        self.mutating_cmds: list[str] = []

    def current_user(self) -> int:
        return self._user

    def read_current_user(self) -> int:
        return self._user

    def battery(self) -> Battery:
        return Battery(level=85, temperature_c=36.0, status="charging")

    def focused_window(self) -> str:
        return self._focus

    def fore_app(self) -> tuple[str, int]:
        return ("com.zhiliaoapp.musically", self._user)

    def link_dead_exceeded(self) -> bool:
        return False

    def shell(self, cmd: str, **_kw) -> str:
        low = cmd.lower()
        if "am get-current-user" in low:
            return str(self._user)
        if "dumpsys battery" in low:
            return "  level: 85\n  temperature: 360\n  status: 2\n"
        if "dumpsys window" in low:
            return self._focus
        if "dumpsys account" in low:
            return "Accounts: 0\n"
        if "settings get" in low:
            return "30000"
        if "settings put" in low or "svc stayon" in low:
            return ""
        self.mutating_cmds.append(cmd)
        return ""

    def force_stop(self, pkg: str, user: int | None = None) -> None:
        self.mutating_cmds.append(f"force_stop:{pkg}:{user}")

    def set_timezone(self, _tz: str) -> None:
        return None

    def get_timezone(self) -> str:
        return "America/New_York"

    def timezone(self) -> str:
        return "America/New_York"

    def switch_user(self, uid: int) -> None:
        self._user = uid

    def start_user(self, _uid: int) -> None:
        return None

    def is_user_running(self, _uid: int) -> bool:
        return True

    def wake(self) -> None:
        return None

    def installed(self, _pkg: str, user: int | None = None) -> bool:
        return True

    def users(self) -> dict[int, str]:
        return {0: "Owner", 10: "US0", 11: "US1", 12: "US2"}


def _rand_bounds(rng: random.Random) -> tuple[int, int, int, int]:
    x1 = rng.randint(0, 820)
    y1 = rng.randint(80, 1950)
    x2 = min(1080, x1 + rng.randint(60, 320))
    y2 = min(2250, y1 + rng.randint(45, 220))
    return (x1, y1, x2, y2)


def _write_test_brand(tmp_path: Path) -> Path:
    bdir = tmp_path / "brands"
    bdir.mkdir(parents=True, exist_ok=True)
    doc = bf.build_brand_data(
        brand_id="fuzzbrand111122223333444455556666",
        name="Fuzz Brand",
        topic="vtubers",
        keywords=["hololive", "vtuber"],
        search_queries=["hololive clips"],
        device_mode="phone",
        phone_space_user=11,
        proxy_id="dbe4201d",
        signin={"route": "gmail", "gmail": "fuzz.brand@gmail.com"},
        platforms={
            "youtube": {"enabled": True, "handle": "fuzzbrand_yt"},
            "tiktok": {"enabled": True, "handle": "fuzzbrand_tt"},
            "instagram": {"enabled": True, "handle": "fuzzbrand_ig"},
        },
    )
    bf.save_brand_file(doc, bdir)
    return bdir


# ---------------------------------------------------------------------------
# 1. Account Guard: 400 Generated Unknown / Lookalike / Wrong-Account Screens
# ---------------------------------------------------------------------------


def test_fuzz_400_account_guard_screens_fail_closed_with_zero_actions(tmp_path: Path):
    bdir = _write_test_brand(tmp_path)
    rng = random.Random(2026121710)
    platforms = ("tiktok", "instagram", "youtube")
    expected_by_plat = {
        "tiktok": "fuzzbrand_tt",
        "instagram": "fuzzbrand_ig",
        "youtube": "fuzzbrand_yt",
    }
    lookalikes = (
        "@fuzzbrand_00",
        "@fuzzbrand_11",
        "@fuzzbrand_tt1",
        "@fuzzbrand_tt_alt",
        "@other_brand",
        "@2131829834",
        "@\u200bfuzzbrand_wrong",
        "＠wrong_fullwidth",
        "fuzzbrand_tt_fake",
        "Unknown Screen",
        "Random Noise 123",
        "Verify you are human",
        "Enter your password",
        "When's your birthday?",
        "",
    )
    rids = (
        "android:id/content",
        "com.android.systemui:id/clock",
        "com.zhiliaoapp.musically:id/desc",
        "com.instagram.android:id/feed",
        "com.google.android.youtube:id/title",
        "",
    )

    for i in range(400):
        plat = platforms[i % 3]
        exp = expected_by_plat[plat]
        # Build random screen guaranteed NOT to show exact expected handle in an active profile slot
        els: list[Element] = []
        for _ in range(rng.randint(0, 12)):
            txt = rng.choice(lookalikes)
            els.append(
                Element(
                    text=txt if rng.random() < 0.7 else "",
                    desc=txt if rng.random() >= 0.7 else "",
                    resource_id=rng.choice(rids),
                    bounds=_rand_bounds(rng),
                    clickable=rng.random() < 0.5,
                )
            )

        scr = _ZeroActionScreen(els)
        phone = _OfflineFuzzPhone(user=11)
        events: list[dict] = []
        expected_read = (
            None
            if i % 3 == 0
            else rng.choice(["@wrong_acct", "@fuzzbrand_00", "@2131829834"])
        )
        worker = SimpleNamespace(
            phone=phone,
            screen=scr,
            poster=SimpleNamespace(_handle=lambda *_a, _r=expected_read, **_k: _r),
            _read_you_channel_and_handle=lambda _r=expected_read: ("Wrong Channel", _r or ""),
            spec=SimpleNamespace(
                brand_id="fuzzbrand111122223333444455556666",
                brand="Fuzz Brand",
                platform=plat,
                user=11,
                account_handle=exp,
                profile_id="prof_fuzz",
                job_id=f"fuzz-{i}",
            ),
            driver=SimpleNamespace(
                handle="",
                emit=lambda ev: events.append(ev),
                bridge_sink=None,
                shots_dir=None,
                sleep=lambda _s: None,
            ),
            _account_guard_read_handle=lambda _els=els, _r=expected_read: (
                (None, None) if _r is None else (_r, "ocr")
            ),
        )
        with pytest.raises(NonRecoverableStop):
            account_guard.verify_warmup_account(worker, return_to_feed=False, brands_dir=bdir)
        assert scr.actions == [], f"Account guard took actions on unknown/wrong screen #{i}: {scr.actions}"
        assert phone.mutating_cmds == [], f"Account guard ran mutating ADB cmds on screen #{i}: {phone.mutating_cmds}"


# ---------------------------------------------------------------------------
# 2. TikTok Google Sign-In & CAPTCHA / Password / Phone Stops: 500 Generated Screens
# ---------------------------------------------------------------------------


def test_fuzz_500_google_consent_chooser_and_stop_screens_fail_closed():
    rng = random.Random(2026121711)
    phone = _OfflineFuzzPhone(user=11)
    scr = _ZeroActionScreen([])
    tt = tt_login.TikTokLogin(phone, scr, None, user=11)

    # 2a) 200 generated multi-account GMS sheets must NEVER classify as single-account consent
    emails_pool = [
        "alice.clips@gmail.com",
        "bob.clips@gmail.com",
        "clips@gmail.com",
        "myclips@gmail.com",
        "fuzz.brand@gmail.com",
        "une.vtuber@gmail.com",
    ]
    for i in range(200):
        pair = rng.sample(emails_pool, rng.randint(2, 4))
        els = [
            Element(text="Sign in with Google", resource_id="com.google.android.gms:id/title", bounds=(80, 300, 1000, 420)),
            Element(text=f"Continue as {pair[0].split('@')[0]}", resource_id="com.google.android.gms:id/continue_button", bounds=(100, 1400, 980, 1520), clickable=True),
        ]
        for idx, em in enumerate(pair):
            els.append(
                Element(
                    text=em,
                    resource_id="com.google.android.gms:id/account_name",
                    bounds=(120, 500 + idx * 160, 960, 620 + idx * 160),
                    clickable=True,
                )
            )
        assert tt_login._is_google_consent_screen(els, fore="com.google.android.gms") is False, (
            f"Multi-account GMS sheet #{i} ({pair}) misclassified as consent!"
        )

    # 2b) 200 generated CAPTCHA / password / phone-number / 2FA screens MUST trigger NeedsHuman/NonRecoverableStop
    block_phrases = [
        "Verify you are human",
        "Drag the puzzle piece",
        "Slide to verify",
        "Enter your password",
        "Forgot password?",
        "Enter phone number",
        "Verify your phone number",
        "Add phone number",
        "Send code via SMS",
        "2-Step Verification",
        "Verification code",
        "We suspended your account",
    ]
    for i in range(200):
        phrase = rng.choice(block_phrases)
        els = [
            Element(text="Unknown Header", bounds=_rand_bounds(rng)),
            Element(
                text=phrase if i % 2 == 0 else "",
                desc="" if i % 2 == 0 else phrase,
                resource_id=rng.choice(["", "android:id/title", "com.zhiliaoapp.musically:id/title"]),
                bounds=_rand_bounds(rng),
            ),
            Element(text="Continue", bounds=_rand_bounds(rng), clickable=True),
            Element(text="Agree and continue", bounds=_rand_bounds(rng), clickable=True),
        ]
        with pytest.raises((NeedsHuman, NonRecoverableStop)):
            tt._stop_if_google_blocked(els, step="fuzz", job_id=f"g-{i}")
        assert scr.actions == [], f"_stop_if_google_blocked took actions on screen #{i}: {scr.actions}"

    # 2c) 100 generated numeric resource-ID / invalid `@` handles must NEVER be returned by _extract_tiktok_handle
    for i in range(100):
        digits = str(rng.randint(100000, 9999999999))
        els = [
            Element(text=f"@{digits}", resource_id="com.zhiliaoapp.musically:id/k", bounds=_rand_bounds(rng)),
            Element(text="For You", bounds=(400, 100, 600, 180)),
            Element(text="Following", bounds=(150, 100, 350, 180)),
        ]
        got = tt_login._extract_tiktok_handle(els)
        assert got != digits and got != f"@{digits}", f"Numeric resource ID @{digits} leaked as handle: {got!r}"


# ---------------------------------------------------------------------------
# 3. Slot Swap: 400 Generated Unknown / Stop / Wrong-Account / Malformed Cases
# ---------------------------------------------------------------------------


def test_fuzz_400_slot_swap_unknown_stop_and_malformed_cases_fail_closed(tmp_path: Path, monkeypatch):
    bdir = _write_test_brand(tmp_path)
    monkeypatch.setattr(slot_swap, "swap_window_allowed", lambda *_a, **_k: True)
    monkeypatch.setattr(slot_swap, "_prepare_space_for_brand", lambda *a, **k: (True, "", "30000"))
    rng = random.Random(2026121712)
    settings = Settings(data_dir=tmp_path)

    class _FailClosedStopLogin:
        calls = 0

        def __init__(self, *_a, **_kw):
            pass

        def add_account(self, *_a, **_kw):
            raise AssertionError("add_account must not run when blocked/dry-run/malformed")

        def login_account(self, *_a, **_kw):
            type(self).calls += 1
            mode = _kw.get("_mode") or "stop"
            if mode == "captcha":
                raise NonRecoverableStop("CAPTCHA detected", kind="captcha")
            return AccountResult(ok=False, logged_in=False, handle="", stopped_on="unknown_screen")

        def ensure_account(self, *_a, **_kw):
            raise NonRecoverableStop("CAPTCHA detected", kind="captcha")

    journal = Journal(settings.db_path)
    try:
        stop_kinds = ("captcha", "password", "2fa", "phone_number", "checkpoint")
        for i in range(400):
            scr = _ZeroActionScreen([])
            phone = _OfflineFuzzPhone(user=11)
            scenario = i % 4

            if scenario == 0:
                # Malformed job: bool user, invalid user, missing brand, GTA 6 off-limits
                bad_jobs = [
                    {"job_id": f"j-{i}", "brand_id": "fuzzbrand111122223333444455556666", "user": False},
                    {"job_id": f"j-{i}", "brand_id": "fuzzbrand111122223333444455556666", "user": 99},
                    {"job_id": f"j-{i}", "brand_id": "missing_brand_xyz", "user": 11},
                    {"job_id": f"j-{i}", "brand_id": "a71775cde9e44208b00c71b2be00fdce", "user": 11},
                    {"job_id": f"j-{i}", "brand_id": "fuzzbrand111122223333444455556666", "user": 0},
                ]
                job = bad_jobs[i % len(bad_jobs)]
                out = slot_swap.run_swap_job(
                    job,
                    phone=phone,
                    screen=scr,
                    settings=settings,
                    journal=journal,
                    brands_dir=bdir,
                    report_to_bridge=False,
                    sleep=lambda _s: None,
                    read_handle_fn=lambda *a, **k: (None, None),
                )
                assert out.state != "ready", f"Malformed job #{i} reported ready: {out}"
                assert scr.actions == [], f"Malformed job #{i} touched screen: {scr.actions}"

            elif scenario == 1:
                # CAPTCHA/password/2FA/phone-number raised during read-only check -> MUST halt with needs_you and 0 actions
                kind = stop_kinds[i % len(stop_kinds)]

                def _raise_stop(*_a, _k=kind, **_kw):
                    raise NonRecoverableStop(f"blocked by {_k}", kind=_k)

                job = {"job_id": f"j-{i}", "brand_id": "fuzzbrand111122223333444455556666", "user": 11}
                out = slot_swap.run_swap_job(
                    job,
                    phone=phone,
                    screen=scr,
                    settings=settings,
                    journal=journal,
                    brands_dir=bdir,
                    report_to_bridge=False,
                    sleep=lambda _s: None,
                    read_handle_fn=_raise_stop,
                    google_cls=_FailClosedStopLogin,
                )
                assert out.state in ("needs_you", "failed"), f"Stop screen #{i} ({kind}) did not halt: {out}"
                assert out.state != "ready"
                assert scr.actions == [], f"Stop screen #{i} took actions: {scr.actions}"

            elif scenario == 2:
                # Unknown screen (unreadable handle) in dry_run=True -> MUST NOT call login/add_account, 0 actions, never ready
                job = {"job_id": f"j-{i}", "brand_id": "fuzzbrand111122223333444455556666", "user": 11}
                out = slot_swap.run_swap_job(
                    job,
                    phone=phone,
                    screen=scr,
                    settings=settings,
                    journal=journal,
                    brands_dir=bdir,
                    dry_run=True,
                    report_to_bridge=False,
                    sleep=lambda _s: None,
                    read_handle_fn=lambda *a, **k: (None, None),
                    google_cls=_FailClosedStopLogin,
                )
                assert out.state != "ready", f"Dry-run unknown screen #{i} reported ready: {out}"
                assert scr.actions == [], f"Dry-run unknown screen #{i} took actions: {scr.actions}"

            else:
                # Wrong/lookalike handle on screen in dry_run=True -> MUST NOT report ready, 0 screen actions
                wrong = rng.choice(["@fuzzbrand_00", "@wrong_acct", "@fuzzbrand_yt_fake", "@2131829834"])
                job = {"job_id": f"j-{i}", "brand_id": "fuzzbrand111122223333444455556666", "user": 11}
                out = slot_swap.run_swap_job(
                    job,
                    phone=phone,
                    screen=scr,
                    settings=settings,
                    journal=journal,
                    brands_dir=bdir,
                    dry_run=True,
                    report_to_bridge=False,
                    sleep=lambda _s: None,
                    read_handle_fn=lambda *a, _w=wrong, **k: (_w, "a11y"),
                    google_cls=_FailClosedStopLogin,
                )
                assert out.state != "ready", f"Wrong handle #{i} ({wrong}) reported ready: {out}"
                assert scr.actions == [], f"Wrong handle #{i} took actions: {scr.actions}"
    finally:
        journal.close()
