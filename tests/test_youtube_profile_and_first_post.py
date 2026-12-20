"""Tests for Bugs #16 & #17: YouTube profile_setup already-on-channel & Litho Shorts OCR in PhoneGateReader.feed."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from robotapp.adb import AdbPhone
from robotapp.fake import FakePhone, fake_warmup_guard
from robotapp.ui import Element
from robotapp.warmup.base import VTUBERS_BRAND_ID, WarmupSessionDriver, WarmupSpec
from robotapp.warmup.first_post import PhoneGateReader
from robotapp.warmup.profile_setup import setup_youtube_profile


class _AlreadyOnChannelScreen:
    """Simulates YouTube You tab restoring the Channel back-stack (Edit channel visible, no View channel)."""

    def __init__(self) -> None:
        self.state = "channel"
        self.typed: list[str] = []

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def tap(self, el: Element) -> None:
        if self.state == "channel" and el.says("Edit channel"):
            self.state = "edit_channel"
        elif self.state == "edit_channel" and el.says("Edit description"):
            self.state = "desc_editor"
        elif self.state == "desc_editor" and el.says("Save"):
            self.state = "edit_channel"

    def set_text(self, text: str) -> None:
        self.typed.append(text)

    def press_back(self) -> None:
        if self.state == "desc_editor":
            self.state = "edit_channel"
        elif self.state == "edit_channel":
            self.state = "channel"

    def elements(self, force_ocr: bool = False) -> list[Element]:
        del force_ocr
        if self.state == "channel":
            return [
                Element(text="@vtubersclips90", bounds=(40, 320, 480, 380)),
                Element(desc="Edit channel", text="Edit channel", bounds=(820, 520, 1020, 620), clickable=True),
            ]
        if self.state == "edit_channel":
            return [
                Element(text="Edit channel", bounds=(160, 120, 600, 200)),
                Element(desc="Edit description", text="Edit description", bounds=(40, 760, 1040, 860), clickable=True),
            ]
        return [
            Element(text="", bounds=(40, 360, 1040, 560), clickable=True),
            Element(text="Save", bounds=(860, 120, 1040, 220), clickable=True),
        ]


def test_youtube_profile_setup_skips_view_channel_when_you_tab_restores_channel_page() -> None:
    events: list[dict] = []
    bio = "lurking in chat since the first stream, mostly here for the chaos and the snacks"
    spec = WarmupSpec(
        job_id="yt-bug16-bio",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-yt",
        platform="youtube",
        day_index=4,
        targets={"watch_time_s": 420},
        account_handle="vtubersclips90",
        profile_setup={"enabled": True, "dry_run": False, "fields": ["bio"], "max_fields": 1, "bio": bio},
    )
    screen = _AlreadyOnChannelScreen()
    driver = WarmupSessionDriver(spec, FakePhone(guard=fake_warmup_guard()), screen, events.append, clock=lambda: 100.0, sleep=lambda _s: None)
    poster = SimpleNamespace(_open_you=lambda: None, _back_to_feed=lambda: None)

    assert setup_youtube_profile(driver, poster) is True
    assert screen.typed == [bio]
    ev = [e for e in events if e.get("t") == "profile_setup"][-1]
    assert ev["ok"] is True and ev["verified"].get("bio") is True


def test_first_post_youtube_feed_uses_ocr_fallback_for_litho_shorts(monkeypatch) -> None:
    shorts_nav = [Element(text="Shorts", desc="Shorts", bounds=(216, 2200, 432, 2340), clickable=True)]
    litho_frame = [Element(resource_id="com.google.android.youtube:id/reel_watch_fragment_root", bounds=(0, 0, 1080, 2190))]

    class _LithoShortsScreen:
        def __init__(self) -> None:
            self.idx = 0

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def tap(self, _el: Element) -> None:
            self.idx = 1

        def swipe_curve(self, _plan) -> None:
            self.idx += 1

        def swipe_up(self) -> None:
            self.idx += 1

        def elements(self, force_ocr: bool = False) -> list[Element]:
            del force_ocr
            return shorts_nav if self.idx == 0 else litho_frame

    screen = _LithoShortsScreen()
    phone = AdbPhone(Path("adb"), "0953925324001286", guard=fake_warmup_guard())
    spec = SimpleNamespace(
        platform="youtube",
        account_handle="vtubersclips90",
        own_handles=set(),
        niche_keywords={"vtuber", "hololive"},
        test_mode=False,
        must_finish_by=None,
        user=11,
    )
    driver = SimpleNamespace(
        check_environment=lambda *_a, **_kw: None,
        safe_tap=lambda el: (screen.tap(el) or True),
        pause=lambda _s: None,
        sleep=lambda _s: None,
        swipe_next_feed_item=lambda: screen.swipe_up(),
        brand_ref=lambda: VTUBERS_BRAND_ID,
        _learned_handles=set(),
        wall_clock=lambda: None,
        app_package="com.google.android.youtube",
    )
    ocr_items = [
        ("@hololive", "Hololive VTuber funny clip #1"),
        ("@moricalliope", "Mori Calliope hololive stream #2"),
        ("", ""),
    ]
    ocr_iter = iter(ocr_items)
    worker = SimpleNamespace(
        driver=driver,
        spec=spec,
        screen=screen,
        phone=phone,
        poster=SimpleNamespace(_back_to_feed=lambda: None),
        _extract_shorts_meta=lambda _els: ("", ""),
        _extract_shorts_meta_with_ocr=lambda _els: next(ocr_iter, ("", "")),
    )

    # Stub enrich_feed_niche to pass through OCR creator/caption without live ADB screenshot calls.
    from robotapp.warmup import first_post as fp_mod

    monkeypatch.setattr(
        fp_mod,
        "enrich_feed_niche",
        lambda _p, _s, els, **kw: SimpleNamespace(
            elements=els,
            creator=kw.get("creator", ""),
            caption=kw.get("caption", ""),
            signals=SimpleNamespace(
                text=f"{kw.get('creator', '')} {kw.get('caption', '')}".strip(),
                primary_handle=kw.get("creator", ""),
                ocr_text="",
                display_name="",
                audio="",
                search_topic="",
            ),
            reason="",
            source="",
            image_dhash="",
        ),
    )

    items = PhoneGateReader(worker).feed()
    assert len(items) == 2
    assert items[0]["creator"] == "@hololive"
    assert items[1]["creator"] == "@moricalliope"


def test_youtube_verify_seed_channel_accepts_ocr_zero_o_homoglyph_only_with_verified_title() -> None:
    from robotapp.warmup.youtube import YouTubeWarmup

    class _OcrChannelScreen:
        def __init__(self, title_text: str) -> None:
            self.title_text = title_text

        def size(self) -> tuple[int, int]:
            return (1080, 2460)

        def elements(self, force_ocr: bool = False) -> list[Element]:
            base = [
                Element(text="Home", bounds=(40, 820, 220, 900)),
                Element(text="Videos", bounds=(240, 820, 440, 900)),
                Element(text="Shorts", bounds=(460, 820, 660, 900)),
            ]
            if force_ocr:
                return base + [
                    Element(text=self.title_text, bounds=(40, 320, 780, 400)),
                    Element(text="@fuwam0c0ch", bounds=(40, 420, 440, 480)),
                ]
            return base

    spec = WarmupSpec(
        job_id="yt-bug19-ocr-0o",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-yt",
        platform="youtube",
        day_index=4,
        targets={"watch_time_s": 360},
        account_handle="vtubersclips90",
    )
    phone = FakePhone(guard=fake_warmup_guard())

    # Verified title matches -> OCR-only 0/o homoglyph accepted.
    d1 = WarmupSessionDriver(spec, phone, _OcrChannelScreen("FUWAMOCO Ch. hololive-EN"), lambda _e: None, clock=lambda: 100.0, sleep=lambda _s: None)
    assert YouTubeWarmup(d1)._verify_seed_channel("fuwamococh", "FUWAMOCO Ch. hololive-EN") == "fuwamococh"

    # Unrelated title -> MUST NOT equate @fuwam0c0ch to fuwamococh!
    d2 = WarmupSessionDriver(spec, phone, _OcrChannelScreen("Impostor Channel"), lambda _e: None, clock=lambda: 100.0, sleep=lambda _s: None)
    assert YouTubeWarmup(d2)._verify_seed_channel("fuwamococh", "FUWAMOCO Ch. hololive-EN") == "fuwam0c0ch"


def test_youtube_profile_setup_matches_add_a_description_and_unchanged_bio() -> None:
    bio = "lurking in chat since the first stream, mostly here for the chaos and the snacks"

    class _AddDescScreen(_AlreadyOnChannelScreen):
        def tap(self, el: Element) -> None:
            if self.state == "channel" and el.says("Edit channel"):
                self.state = "edit_channel"
            elif self.state == "edit_channel" and "description" in f"{el.text} {el.desc}".lower():
                self.state = "desc_editor"

        def elements(self, force_ocr: bool = False) -> list[Element]:
            del force_ocr
            if self.state == "edit_channel":
                return [
                    Element(text="Edit channel", bounds=(160, 120, 600, 200)),
                    Element(text="Add a description", bounds=(40, 760, 1040, 860), clickable=True),
                ]
            if self.state == "desc_editor":
                return [
                    Element(text=bio, bounds=(40, 360, 1040, 560), clickable=True),
                    Element(text="Save", bounds=(860, 120, 1040, 220), clickable=True, enabled=False),
                ]
            return super().elements()

    events: list[dict] = []
    spec = WarmupSpec(
        job_id="yt-bug20-desc",
        brand="vtubers",
        brand_id=VTUBERS_BRAND_ID,
        user=11,
        proxy_id="p1",
        profile_id="prof-yt",
        platform="youtube",
        day_index=4,
        targets={"watch_time_s": 360},
        account_handle="vtubersclips90",
        profile_setup={"enabled": True, "dry_run": False, "fields": ["bio"], "max_fields": 1, "bio": bio},
    )
    driver = WarmupSessionDriver(spec, FakePhone(guard=fake_warmup_guard()), _AddDescScreen(), events.append, clock=lambda: 100.0, sleep=lambda _s: None)
    poster = SimpleNamespace(_open_you=lambda: None, _back_to_feed=lambda: None)
    assert setup_youtube_profile(driver, poster) is True
    ev = [e for e in events if e.get("t") == "profile_setup"][-1]
    assert ev["ok"] is True and ev["verified"].get("bio") is True
