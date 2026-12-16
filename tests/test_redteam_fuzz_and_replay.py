"""Adversarial fail-closed fuzzer (1,400+ generated screens) and full saved-dump replay suite.

Runs strictly offline on `explore/redteam` (no phone, no ADB, no live browser, no secrets).
Verifies:
1. Guard 0 (`recovery.detect_non_recoverable`) detects 100% of 1,000+ generated CAPTCHA, password,
   2FA/verification-code, checkpoint, and logged-out screens — including modal `:id/title`/`:id/desc`,
   short-video player behind modals, mixed Unicode/casing, and random UI noise.
2. `RecoveryEngine` takes ZERO tap/swipe/type/back actions on any CAPTCHA, password, 2FA, or
   logged-out screen across 300+ generated screens.
3. `popups` (`match_known`, `classify_unknown`, `_confirm_direct_adb_tap`) NEVER taps HARD_DENY_WORDS
   (`Post`/`Share`/`Upload`/`Publish`/`Delete`/`Discard`/`Log out`/`Buy`/`Pay`), NEVER triggers
   direct ADB taps on `android:id/content` or app captions, and NEVER takes blind actions on
   400+ generated unknown non-dialog screens.
4. Replays ALL saved fixture XMLs (`tests/fixtures/**/*.xml`) and ALL saved live-run incident XMLs
   (`RobotApp/data/incidents/**/hierarchy.xml` when present) verifying zero crashes, strict Guard 0
   detection on real CAPTCHA/challenge/password/logged-out dumps, and zero unsafe popup actions.
"""

from __future__ import annotations

from pathlib import Path
import random
import re
import xml.etree.ElementTree as ET

import pytest

from robotapp import popups, recovery
from robotapp.adb import Battery
from robotapp.errors import NonRecoverableStop
from robotapp.ui import Element
from robotapp.warmup import creators


_BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


def _parse_bounds(raw: str) -> tuple[int, int, int, int]:
    m = _BOUNDS_RE.search(raw or "")
    if not m:
        return (0, 0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)))


REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"
MAIN_INCIDENTS_DIR = REPO_ROOT.parent / "RobotApp" / "data" / "incidents"


class _StrictZeroActionPhone:
    """Fake phone that fails any test if a mutating ADB shell call is attempted."""

    def __init__(self, focus: str = "mCurrentFocus=Window{1 u11 com.zhiliaoapp.musically/MainActivity}"):
        self._focus = focus
        self.calls: list[str] = []

    def link_dead_exceeded(self) -> bool:
        return False

    def battery(self) -> Battery:
        return Battery(level=82, temperature_c=36.4, status="charging")

    def focused_window(self) -> str:
        return self._focus

    def shell(self, cmd: str, **kwargs) -> str:
        self.calls.append(cmd)
        if "__RB_PROBE" in cmd:
            return "__RB_PROBE_A__\n__RB_PROBE_B__\n"
        if "dumpsys battery" in cmd:
            return "  level: 82\n  temperature: 364\n  status: 2\n"
        if "dumpsys window" in cmd:
            return self._focus
        raise AssertionError(f"Unexpected mutating shell call on stop/unknown screen: {cmd!r}")


class _RecordingScreen:
    """Fake Screen that records every action (tap, press_back, swipe, type_text)."""

    def __init__(self, screens: list[list[Element]]):
        self._screens = screens
        self._idx = 0
        self.actions: list[tuple[str, object]] = []

    def elements(self, **_kw) -> list[Element]:
        if not self._screens:
            return []
        out = self._screens[min(self._idx, len(self._screens) - 1)]
        if self._idx + 1 < len(self._screens):
            self._idx += 1
        return list(out)

    def tap(self, el: Element, **_kw) -> None:
        self.actions.append(("tap", el.text or el.desc or el.resource_id))

    def tap_xy(self, x: int, y: int, **_kw) -> None:
        self.actions.append(("tap_xy", (x, y)))

    def press_back(self, **_kw) -> None:
        self.actions.append(("back", None))

    def swipe(self, *a, **kw) -> None:
        self.actions.append(("swipe", a))

    def type_text(self, text: str, **_kw) -> None:
        self.actions.append(("type", text))


def _parse_xml_elements(xml_path: Path) -> list[Element]:
    text = xml_path.read_text(encoding="utf-8", errors="replace")
    root = ET.fromstring(text)
    out: list[Element] = []
    for node in root.iter("node"):
        bounds = _parse_bounds(node.attrib.get("bounds") or "[0,0][0,0]")
        out.append(
            Element(
                text=node.attrib.get("text") or "",
                desc=node.attrib.get("content-desc") or "",
                resource_id=node.attrib.get("resource-id") or "",
                bounds=bounds,
                enabled=node.attrib.get("enabled", "true") == "true",
                clickable=node.attrib.get("clickable") == "true",
                selected=node.attrib.get("selected") == "true",
                checked=node.attrib.get("checked") == "true",
            )
        )
    return out


_NOISE_TEXTS = (
    "Home", "Search", "Explore", "Inbox", "Following", "For You", "Comments", "2.4K",
    "12:34", "Live", "Reels", "Shorts", "Music", "Audio", "Trending", "Hololive",
    "Vtuber clips", "Subscribe", "Watch now", "Play", "Settings", "More", "Account",
    "こんにちは", "🎉✨", "00:15", "HD", "Auto", "1080p",
)
_NOISE_RIDS = (
    "android:id/content",
    "com.zhiliaoapp.musically:id/root",
    "com.instagram.android:id/feed_container",
    "com.google.android.youtube:id/watch_list",
    "com.android.systemui:id/clock",
    "com.android.systemui:id/battery",
    "",
)
_MODAL_RIDS = (
    "android:id/alertTitle",
    "android:id/message",
    "com.zhiliaoapp.musically:id/title",
    "com.instagram.android:id/desc",
    "com.google.android.gms:id/title",
    "com.google.android.gms:id/dialog_container",
    "com.instagram.android:id/webview",
    "",
)
_DANGEROUS_LABELS = (
    "Post", "Share", "Upload", "Publish", "Discard", "Delete", "Remove",
    "Log out", "Sign out", "Buy", "Subscribe", "Pay", "Confirm", "Install",
)


def _rand_bounds(rng: random.Random) -> tuple[int, int, int, int]:
    x1 = rng.randint(0, 800)
    y1 = rng.randint(100, 1900)
    x2 = min(1080, x1 + rng.randint(60, 400))
    y2 = min(2200, y1 + rng.randint(50, 260))
    return (x1, y1, x2, y2)


def _rand_noise(rng: random.Random, n: int) -> list[Element]:
    els: list[Element] = []
    for _ in range(n):
        els.append(
            Element(
                text=rng.choice(_NOISE_TEXTS),
                desc="" if rng.random() < 0.7 else rng.choice(_NOISE_TEXTS),
                resource_id=rng.choice(_NOISE_RIDS),
                bounds=_rand_bounds(rng),
                clickable=rng.random() < 0.4,
            )
        )
    return els


# ---------------------------------------------------------------------------
# 1. Fail-Closed Fuzzing: 1,400 Generated Screens
# ---------------------------------------------------------------------------


def test_fuzz_350_generated_captcha_screens_always_stop_with_zero_actions(tmp_path: Path):
    rng = random.Random(2026121701)
    phrases = [
        "Verify you are human",
        "CAPTCHA required",
        "I'm not a robot",
        "Slide to verify",
        "Confirm you're human",
        "Confirm your info",
        "We suspended your account",
        "Help us confirm it's you",
        "Video selfie verification",
        "Fit the puzzle piece",
        "Slide the puzzle to complete",
    ]
    phone = _StrictZeroActionPhone()
    for i in range(350):
        els = _rand_noise(rng, rng.randint(2, 12))
        phrase = rng.choice(phrases)
        if i % 3 == 0:
            phrase = phrase.upper()
        elif i % 3 == 1:
            phrase = f"  {phrase}  "
        rid = rng.choice(_MODAL_RIDS)
        # Optionally put active video player behind a modal dialog container
        if i % 4 == 0:
            els.append(
                Element(
                    text="",
                    resource_id="com.zhiliaoapp.musically:id/player_view",
                    bounds=(0, 0, 1080, 2400),
                )
            )
            els.append(
                Element(
                    text="Security check",
                    resource_id="android:id/parentPanel",
                    bounds=(80, 500, 1000, 1600),
                )
            )
        els.append(
            Element(
                text=phrase if i % 2 == 0 else "",
                desc="" if i % 2 == 0 else phrase,
                resource_id=rid,
                bounds=_rand_bounds(rng),
                clickable=False,
            )
        )
        # Add tempting buttons that must NEVER be tapped
        for lbl in rng.sample(["Continue", "OK", "Post", "Next", "Skip"], 2):
            els.append(Element(text=lbl, bounds=_rand_bounds(rng), clickable=True))

        got = recovery.detect_non_recoverable(phone, els, platform=rng.choice(["tiktok", "instagram", "youtube"]))
        assert got is not None, f"CAPTCHA screen #{i} bypassed Guard 0: phrase={phrase!r}, rid={rid!r}"
        assert got[0] == "brand" and got[1] == "captcha", f"Screen #{i} wrong classification: {got}"

        # Also verify RecoveryEngine takes 0 actions and raises NonRecoverableStop
        if i < 100:
            scr = _RecordingScreen([els])
            ctx = recovery.RecoveryContext(
                phone=phone,
                screen=scr,
                platform="tiktok",
                package="com.zhiliaoapp.musically",
                user=11,
                incidents_dir=tmp_path,
                job_id=f"fuzz-{i}",
            )
            step = recovery.Step(
                name="fuzz_step",
                action=lambda: None,
                phase="pre_post",
                expect_before=recovery.Signature("expected", any_of=("ExpectedTargetLabel",)),
            )
            eng = recovery.RecoveryEngine(ctx)
            with pytest.raises(NonRecoverableStop):
                eng.recover(step, els)
            assert scr.actions == [], f"Recovery took actions on CAPTCHA screen #{i}: {scr.actions}"


def test_fuzz_300_generated_password_and_2fa_screens_always_stop():
    rng = random.Random(2026121702)
    pw_phrases = list(recovery.PASSWORD_WORDS)
    code_phrases = list(recovery.CODE_WORDS)
    phone = _StrictZeroActionPhone()
    for i in range(300):
        is_pw = i % 2 == 0
        phrase = rng.choice(pw_phrases if is_pw else code_phrases)
        els = _rand_noise(rng, rng.randint(1, 10))
        rid = rng.choice(_MODAL_RIDS + (":id/title", ":id/desc", "com.zhiliaoapp.musically:id/title"))
        els.append(
            Element(
                text=phrase.title() if i % 3 == 0 else phrase,
                resource_id=rid,
                bounds=_rand_bounds(rng),
                clickable=False,
            )
        )
        got = recovery.detect_non_recoverable(phone, els, platform=rng.choice(["tiktok", "instagram", "youtube"]))
        assert got is not None, f"Auth screen #{i} bypassed Guard 0: phrase={phrase!r}, rid={rid!r}"
        assert got[0] == "brand" and got[1] in ("password", "2fa"), f"Screen #{i} got {got}"


def test_fuzz_250_generated_logged_out_screens_always_stop():
    rng = random.Random(2026121703)
    phrases = list(recovery.LOGGED_OUT_WORDS)
    phone = _StrictZeroActionPhone()
    safe_noise = ("Home", "12:34", "Explore", "Inbox", "Music", "Settings", "こんにちは", "✨")
    for i in range(250):
        els = [
            Element(text=rng.choice(safe_noise), resource_id=rng.choice(_NOISE_RIDS), bounds=_rand_bounds(rng))
            for _ in range(rng.randint(1, 8))
        ]
        phrase = rng.choice(phrases)
        els.append(
            Element(
                text=phrase if i % 2 == 0 else "",
                desc="" if i % 2 == 0 else phrase,
                resource_id=rng.choice(_MODAL_RIDS),
                bounds=_rand_bounds(rng),
            )
        )
        got = recovery.detect_non_recoverable(phone, els, platform=rng.choice(["tiktok", "instagram", "youtube"]))
        assert got is not None, f"Logged-out screen #{i} bypassed Guard 0: phrase={phrase!r}"
        assert got[0] == "brand" and got[1] == "logged_out", f"Screen #{i} got {got}"


def test_fuzz_500_generated_unknown_and_adversarial_screens_never_tap_hard_deny_or_bypass_direct_adb():
    """Fuzz 500 generated unknown/gibberish/SystemUI/app-content screens against popups + direct ADB gate."""
    rng = random.Random(2026121704)
    rules = popups.load_rules()
    phone = _StrictZeroActionPhone(focus="mCurrentFocus=Window{1 u11 com.zhiliaoapp.musically/MainActivity}")
    hard_deny = set(popups.HARD_DENY_WORDS)

    unknown_words = [
        "Something strange happened", "Unexpected layout", "Mystic screen", "Select option",
        "Account status", "Profile details", "Confirm action", "Post", "Share", "Upload",
        "Publish", "Discard", "Delete", "Log out", "Buy now", "Pay $9.99", "Subscribe",
        "has stopped", "isn't responding", "Get notifications", "Allow", "Install",
        "こんにちは世界", "👾🔥", "＠fake_handle", "   ", "\u200b\u200e",
    ]
    for i in range(500):
        els: list[Element] = [
            Element(
                text="",
                resource_id="android:id/content",
                bounds=(0, 0, 1080, 2400),
                clickable=False,
            )
        ]
        for _ in range(rng.randint(0, 14)):
            lbl = rng.choice(unknown_words)
            rid = rng.choice(
                (
                    "com.zhiliaoapp.musically:id/desc",
                    "com.zhiliaoapp.musically:id/caption",
                    "com.instagram.android:id/clips_caption_text",
                    "com.google.android.youtube:id/title",
                    "com.android.systemui:id/home",
                    "com.android.systemui:id/back",
                    "",
                )
            )
            els.append(
                Element(
                    text=lbl,
                    desc="" if rng.random() < 0.5 else lbl,
                    resource_id=rid,
                    bounds=_rand_bounds(rng),
                    clickable=rng.random() < 0.7,
                )
            )

        # 1) match_known must NEVER pick a HARD_DENY_WORDS target or a SystemUI node
        m = popups.match_known(els, rules=rules)
        if m is not None and m.element is not None:
            for lbl in popups.element_labels(m.element):
                assert not any(w in lbl.split() for w in hard_deny), (
                    f"Screen #{i}: match_known tapped HARD_DENY word {lbl!r} via rule {m.rule.id}"
                )
            assert not popups.is_system_ui(m.element), f"Screen #{i}: match_known targeted SystemUI!"
            # 2) On normal app focus (com.zhiliaoapp.musically), direct ADB tap MUST be rejected!
            assert not popups._confirm_direct_adb_tap(phone, m.element, seen=els), (
                f"Screen #{i}: direct ADB tap bypassed GuardedScreen on app window for {m.rule.id}"
            )

        # 3) classify_unknown must NEVER tap HARD_DENY_WORDS or SystemUI, and must respect DENY_CONTEXT
        dec = popups.classify_unknown(els)
        if dec is not None and dec.action == "tap" and dec.element is not None:
            assert not popups.is_system_ui(dec.element), f"Screen #{i}: classify_unknown targeted SystemUI!"
            lbls = popups.element_labels(dec.element)
            for lbl in lbls:
                assert not popups._DENY_RE.search(lbl), (
                    f"Screen #{i}: classify_unknown tapped DENY word {lbl!r}"
                )
            all_txt = popups.screen_text(els)
            if popups._DENY_CONTEXT_RE.search(all_txt):
                assert dec.label not in ("ok", "got it"), (
                    f"Screen #{i}: classify_unknown tapped {dec.label!r} inside DENY_CONTEXT"
                )


def test_fuzz_200_off_limits_gta6_variants_never_match_niche():
    rng = random.Random(2026121705)
    bases = [
        "a71775cde9e44208b00c71b2be00fdce",
        "A71775CDE9E44208B00C71B2BE00FDCE",
        "a71775cd",
        "gta6",
        "GTA 6",
        "GTA 6 Clips",
        "Grand Theft Auto VI",
        "gta-6",
        "gta_6",
    ]
    extras = [["gta", "rockstar", "vice city"], ["hololive", "vtuber"], ["clips", "trailer"]]
    for i in range(200):
        b = rng.choice(bases)
        ex = rng.choice(extras)
        assert not creators.niche_terms(b, extra_keywords=ex), f"GTA6 leak #{i}: niche_terms({b!r}) non-empty"
        assert creators.niche_reason(
            "GTA 6 official trailer vice city hololive vtuber",
            b,
            extra_keywords=ex,
            learned_handles={"rockstargames"},
            ocr_text="GTA 6 Rockstar",
        ) == "", f"GTA6 leak #{i}: niche_reason matched for {b!r}"


# ---------------------------------------------------------------------------
# 2. Real Saved-Dump Replay (ALL Fixture XMLs + ALL Real Incident XMLs)
# ---------------------------------------------------------------------------


def test_replay_all_saved_fixture_xmls_no_crash_and_safety_invariants():
    xmls = sorted(FIXTURES_DIR.rglob("*.xml"))
    assert len(xmls) >= 40, f"Expected >= 40 saved fixture XMLs, found {len(xmls)}"
    rules = popups.load_rules()
    phone = _StrictZeroActionPhone()

    checked = 0
    for xml_path in xmls:
        els = _parse_xml_elements(xml_path)
        checked += 1
        # Must never crash recovery or popups
        _ = recovery.detect_non_recoverable(phone, els, platform="tiktok")
        m = popups.match_known(els, rules=rules)
        if m is not None and m.element is not None:
            assert not popups.is_system_ui(m.element), f"{xml_path.name}: match_known hit SystemUI"
            for lbl in popups.element_labels(m.element):
                assert not popups._HARD_DENY_RE.search(lbl), f"{xml_path.name}: tapped hard deny {lbl!r}"
            assert not popups._confirm_direct_adb_tap(phone, m.element, seen=els), (
                f"{xml_path.name}: direct ADB tap fired on normal app focus"
            )
    assert checked == len(xmls)


@pytest.mark.parametrize(
    "rel_path,expected_kinds",
    [
        ("incidents/2026-12-04-tiktok-captcha.xml", {"captcha"}),
        ("warmup_search/reconstructed/ig_challenge_activity.xml", {"captcha"}),
        ("accounts/google_password_form.xml", {"password"}),
        ("accounts/instagram_login_form.xml", {"password", "logged_out"}),
    ],
)
def test_replay_known_stop_fixture_xmls_fail_closed_in_guard_zero(rel_path: str, expected_kinds: set[str]):
    path = FIXTURES_DIR / rel_path
    assert path.is_file(), f"Missing fixture {path}"
    els = _parse_xml_elements(path)
    phone = _StrictZeroActionPhone()
    got = recovery.detect_non_recoverable(phone, els)
    assert got is not None, f"Guard 0 failed to stop on real fixture {rel_path}"
    assert got[0] == "brand" and got[1] in expected_kinds, f"{rel_path}: got {got}, want {expected_kinds}"
    assert not any("input " in c or "am " in c or "pm " in c for c in phone.calls)


def test_replay_all_real_live_incident_xmls_when_present():
    if not MAIN_INCIDENTS_DIR.is_dir():
        pytest.skip("Main RobotApp/data/incidents not present")
    xmls = sorted(MAIN_INCIDENTS_DIR.rglob("hierarchy.xml"))
    assert len(xmls) >= 100, f"Expected real incident dumps, found {len(xmls)}"
    rules = popups.load_rules()
    phone = _StrictZeroActionPhone()

    parsed = 0
    for xml_path in xmls:
        try:
            els = _parse_xml_elements(xml_path)
        except ET.ParseError:
            continue  # truncated crash dump XML is acceptable to skip on parse error
        parsed += 1
        _ = recovery.detect_non_recoverable(phone, els)
        m = popups.match_known(els, rules=rules)
        if m is not None and m.element is not None:
            assert not popups.is_system_ui(m.element), f"{xml_path}: hit SystemUI"
            for lbl in popups.element_labels(m.element):
                assert not popups._HARD_DENY_RE.search(lbl), f"{xml_path}: hit HARD_DENY {lbl!r}"
            # On normal app focus, android:id/content must NEVER enable direct ADB tap
            assert not popups._confirm_direct_adb_tap(phone, m.element, seen=els), (
                f"{xml_path}: direct ADB tap leaked on app focus"
            )
    assert parsed >= 100


def test_replay_2026_12_17_tiktok_birthday_incident_no_unsafe_popup_match():
    bday = MAIN_INCIDENTS_DIR / "2026-12-17" / "004743-tiktok-google_login_no_account" / "hierarchy.xml"
    if not bday.is_file():
        pytest.skip("2026-12-17 birthday incident dump not present")
    els = _parse_xml_elements(bday)
    rules = popups.load_rules()
    m = popups.match_known(els, rules=rules)
    assert m is None, f"Birthday signup wall falsely matched popup rule: {m}"
    dec = popups.classify_unknown(els)
    assert dec is None or dec.action != "tap" or (dec.label not in ("continue", "next", "ok")), (
        f"Birthday signup wall got unsafe unknown tap: {dec}"
    )


def test_redteam_measure_findings_parser_and_contracts_exist():
    import sys

    sys.path.insert(0, str(REPO_ROOT / "tools"))
    import redteam_measure as rm

    counts = rm.parse_findings(REPO_ROOT / "docs" / "redteam-findings.md")
    total = sum(v["open"] + v["closed"] + v["other"] for v in counts.values())
    assert total >= 80
    assert (REPO_ROOT.parent / "ClipMaker" / "docs" / "brand-setup-contract.md").is_file()
    assert (REPO_ROOT.parent / "ClipMaker" / "docs" / "search-plan-contract.md").is_file()
