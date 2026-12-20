"""Tests for Bugs #4-#5: modern TikTok profile UI (:id/by_ Profile photo, :id/tb5 Bio, singular Follower root)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.ui import Element, parse_hierarchy_xml
from robotapp.warmup.base import VTUBERS_BRAND_ID, WarmupSessionDriver, WarmupSpec
from robotapp.warmup.profile_setup import setup_tiktok_profile

_TT_OWN_PROFILE_XML = Path(__file__).resolve().parent / "fixtures" / "warmup_search" / "tt_profile_own.xml"


class _ModernTikTokProfileScreen:
    """Replays tt_profile_own.xml (with singular 'Follower', :id/by_, :id/tb5, :id/tdz, top-left Edit)."""

    def __init__(self, *, edit_opens_screen: bool = False) -> None:
        self.profile_els = parse_hierarchy_xml(_TT_OWN_PROFILE_XML.read_text(encoding="utf-8"))
        self.edit_opens_screen = edit_opens_screen
        self.state = "profile"
        self.backs = 0
        self.tapped_nav: list[str] = []

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def tap(self, el: Element) -> None:
        if self.state == "profile" and el.says("Edit") and self.edit_opens_screen:
            self.state = "edit_screen"
        elif self.state in {"profile", "edit_screen"} and (
            el.resource_id.endswith(":id/by_") or el.says("Profile photo") or el.says("Change photo")
        ):
            self.state = "photo_sheet"
        elif self.state == "photo_sheet" and el.says("Select from gallery"):
            self.state = "gallery"
        elif self.state == "gallery" and el.desc == "Photo taken today":
            self.state = "crop"
        elif self.state == "crop" and el.says("Save"):
            self.state = "edit_screen" if self.edit_opens_screen else "profile"

    def press_back(self) -> None:
        self.backs += 1
        if self.state in {"photo_sheet", "gallery", "crop", "edit_screen"}:
            self.state = "profile"

    def elements(self, force_ocr: bool = False) -> list[Element]:
        del force_ocr
        if self.state == "profile":
            return list(self.profile_els)
        if self.state == "edit_screen":
            return [
                Element(text="Edit profile", bounds=(300, 120, 780, 200)),
                Element(text="Change photo", bounds=(360, 320, 720, 440), clickable=True),
                Element(text="Name", bounds=(40, 560, 400, 640), clickable=True),
                Element(text="Bio", bounds=(40, 700, 400, 780), clickable=True),
            ]
        if self.state == "photo_sheet":
            return [
                Element(text="Take photo", bounds=(40, 1600, 1040, 1720), clickable=True),
                Element(text="Select from gallery", bounds=(40, 1740, 1040, 1860), clickable=True),
            ]
        if self.state == "gallery":
            return [
                Element(desc="Photo taken today", bounds=(20, 500, 360, 840), clickable=True),
            ]
        return [
            Element(text="Save", bounds=(780, 120, 1040, 220), clickable=True),
        ]


def test_tiktok_profile_setup_modern_inline_avatar_and_no_extra_back(tmp_path: Path, monkeypatch) -> None:
    avatar = tmp_path / "avatar.png"
    avatar.write_bytes(b"\x89PNG\r\n\x1a\n")
    monkeypatch.setattr("robotapp.warmup.profile_setup.push_image", lambda *_a, **_kw: None)

    events: list[dict] = []
    spec = WarmupSpec(
        job_id="tt-bug5-inline-avatar",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-tt",
        platform="tiktok",
        day_index=2,
        targets={"watch_time_s": 300},
        account_handle="vtubersclips70",
        profile_setup={"enabled": True, "dry_run": False, "fields": ["avatar"], "max_fields": 1, "avatar_path": str(avatar)},
    )
    phone = FakePhone(guard=fake_warmup_guard())
    screen = _ModernTikTokProfileScreen(edit_opens_screen=False)
    driver = WarmupSessionDriver(spec, phone, screen, events.append, clock=lambda: 100.0, sleep=lambda _s: None)
    poster = SimpleNamespace(_tap_nav=lambda tab: (screen.tapped_nav.append(tab) or True))

    assert setup_tiktok_profile(driver, poster) is True
    # Regression guard for Bug #4: singular "Follower" + :id/ta5 must match _on_profile_root -> ZERO spurious press_back!
    assert screen.backs == 0
    assert screen.tapped_nav == ["Profile", "Home"]
    ev = [e for e in events if e.get("t") == "profile_setup"][-1]
    assert ev["ok"] is True and ev["verified"].get("avatar") is True


def test_tiktok_profile_setup_modern_inline_bio_recognizes_tb5(tmp_path: Path) -> None:
    events: list[dict] = []
    spec = WarmupSpec(
        job_id="tt-bug5-inline-bio",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-tt",
        platform="tiktok",
        day_index=3,
        targets={"watch_time_s": 300},
        account_handle="vtubersclips70",
        profile_setup={
            "enabled": True,
            "dry_run": False,
            "fields": ["bio"],
            "max_fields": 1,
            "bio": "lurking in chat since the first stream, mostly here for the chaos and the snacks",
        },
    )
    phone = FakePhone(guard=fake_warmup_guard())
    screen = _ModernTikTokProfileScreen(edit_opens_screen=False)
    driver = WarmupSessionDriver(spec, phone, screen, events.append, clock=lambda: 100.0, sleep=lambda _s: None)
    poster = SimpleNamespace(_tap_nav=lambda tab: (screen.tapped_nav.append(tab) or True))

    assert setup_tiktok_profile(driver, poster) is True
    assert screen.backs == 0
    ev = [e for e in events if e.get("t") == "profile_setup"][-1]
    assert ev["ok"] is True and ev["verified"].get("bio") is True


def test_tiktok_profile_setup_edit_screen_bio_already_matches_with_disabled_save() -> None:
    bio = "lurking in chat since the first stream, mostly here for the chaos and the snacks"

    class _EditScreenUnchangedBio:
        def __init__(self) -> None:
            self.state = "profile"

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def tap(self, el: Element) -> None:
            if self.state == "profile" and el.says("Edit"):
                self.state = "edit_screen"
            elif self.state == "edit_screen" and el.says("Bio"):
                self.state = "bio_editor"

        def press_back(self) -> None:
            if self.state == "bio_editor":
                self.state = "edit_screen"
            elif self.state == "edit_screen":
                self.state = "profile"

        def elements(self, force_ocr: bool = False) -> list[Element]:
            del force_ocr
            if self.state == "profile":
                return [
                    Element(text="Edit", bounds=(36, 132, 160, 210), clickable=True),
                    Element(text="@vtubersclips70", resource_id="com.zhiliaoapp.musically:id/ta5", bounds=(36, 406, 332, 451)),
                    Element(text="Follower", bounds=(233, 573, 376, 618)),
                ]
            if self.state == "edit_screen":
                return [
                    Element(text="Edit profile", bounds=(300, 120, 780, 200)),
                    Element(text="Bio", bounds=(40, 700, 400, 780), clickable=True),
                ]
            return [
                Element(text=bio, bounds=(40, 340, 1040, 560), clickable=True),
                Element(text="Save", bounds=(860, 120, 1040, 220), clickable=True, enabled=False),
            ]

    events: list[dict] = []
    spec = WarmupSpec(
        job_id="tt-bug18-bio-unchanged",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-tt",
        platform="tiktok",
        day_index=3,
        targets={"watch_time_s": 300},
        account_handle="vtubersclips70",
        profile_setup={"enabled": True, "dry_run": False, "fields": ["bio"], "max_fields": 1, "bio": bio},
    )
    screen = _EditScreenUnchangedBio()
    driver = WarmupSessionDriver(spec, FakePhone(guard=fake_warmup_guard()), screen, events.append, clock=lambda: 100.0, sleep=lambda _s: None)
    poster = SimpleNamespace(_tap_nav=lambda _tab: True)

    assert setup_tiktok_profile(driver, poster) is True
    ev = [e for e in events if e.get("t") == "profile_setup"][-1]
    assert ev["ok"] is True and ev["verified"].get("bio") is True
