"""Tests for collapsing Notification Shade / waking keyguard in poster `_open()` across all 3 platforms."""

from __future__ import annotations

import pytest

from robotapp.errors import NonRecoverableStop
from robotapp.fake import FakePhone, fake_guard
from robotapp.post.base import dismiss_system_shade_or_keyguard, wake_if_asleep
from robotapp.post.instagram import INSTAGRAM, InstagramPoster
from robotapp.post.tiktok import TikTokPoster
from robotapp.post.youtube import YOUTUBE, YouTubePoster
from robotapp.ui import Element


class _ShadePhone(FakePhone):
    def __init__(self, *, focus: str = "mCurrentFocus=Window{u0 NotificationShade}", policy: str = "isStatusBarKeyguard=false") -> None:
        super().__init__(guard=fake_guard())
        self._focus = focus
        self._policy = policy
        self.shell_calls: list[str] = []

    def focused_window(self) -> str:
        return self._focus

    def shell(self, cmd: str, timeout: float = 30.0) -> str:
        self.shell_calls.append(cmd)
        if "dumpsys power" in cmd:
            return "mWakefulness=Awake\nDisplay Power: state=ON"
        if "dumpsys window policy" in cmd:
            return self._policy
        if cmd == "cmd statusbar collapse":
            self._focus = "mCurrentFocus=Window{u11 com.zhiliaoapp.musically/MainActivity}"
            return ""
        return super().shell(cmd, timeout=timeout)


class _ToggleShadeScreen:
    def __init__(self, shade_els: list[Element], home_els: list[Element], phone: _ShadePhone) -> None:
        self.shade_els = shade_els
        self.home_els = home_els
        self.phone = phone

    def elements(self) -> list[Element]:
        if "cmd statusbar collapse" in self.phone.shell_calls:
            return list(self.home_els)
        return list(self.shade_els)

    def size(self) -> tuple[int, int]:
        return (1080, 2460)

    def screenshot(self, _path) -> None:
        return None

    def press_back(self) -> None:
        return None


def _shade_elements() -> list[Element]:
    return [
        Element(resource_id="com.android.systemui:id/notification_panel", bounds=(0, 0, 1080, 2400)),
        Element(text="Wireless debugging connected", resource_id="com.android.systemui:id/title", bounds=(40, 200, 900, 260)),
        Element(text="Tap to turn off wireless debugging", resource_id="com.android.systemui:id/text", bounds=(40, 260, 900, 320)),
    ]


def test_wake_if_asleep_collapses_unlocked_notification_shade_on_awake_screen() -> None:
    phone = _ShadePhone()
    assert wake_if_asleep(phone, user=11) is True
    assert "cmd statusbar collapse" in phone.shell_calls


def test_dismiss_shade_rejects_secure_bouncer_and_user0_keyguard() -> None:
    phone = _ShadePhone(focus="mCurrentFocus=Window{u0 KeyguardPinView}", policy="isStatusBarKeyguard=true")
    pin_els = [Element(resource_id="com.android.systemui:id/keyguard_pin_view", bounds=(0, 0, 1080, 2400))]
    with pytest.raises(NonRecoverableStop) as exc_info:
        dismiss_system_shade_or_keyguard(phone, pin_els, user=11, package="com.zhiliaoapp.musically")
    assert exc_info.value.kind == "needs_human"

    u0_phone = _ShadePhone(focus="mCurrentFocus=Window{u0 NotificationShade}", policy="isStatusBarKeyguard=true")
    kg_els = [Element(resource_id="com.android.systemui:id/keyguard_clock_container", bounds=(0, 0, 1080, 500))]
    with pytest.raises(NonRecoverableStop) as exc_info2:
        dismiss_system_shade_or_keyguard(u0_phone, kg_els, user=0, package="com.zhiliaoapp.musically")
    assert exc_info2.value.kind == "needs_human"


@pytest.mark.parametrize(
    ("platform", "pkg", "home_els"),
    [
        (
            "tiktok",
            "com.zhiliaoapp.musically",
            [
                Element(text="Home", resource_id="com.zhiliaoapp.musically:id/nav_home", bounds=(0, 2200, 200, 2360)),
                Element(text="For You", resource_id="com.zhiliaoapp.musically:id/top_tab", bounds=(400, 120, 680, 200)),
                Element(text="Profile", resource_id="com.zhiliaoapp.musically:id/nav_profile", bounds=(860, 2200, 1060, 2360)),
            ],
        ),
        (
            "instagram",
            INSTAGRAM,
            [
                Element(desc="Home Feed", resource_id=f"{INSTAGRAM}:id/feed_tab", bounds=(0, 2200, 200, 2360)),
                Element(desc="Your story", resource_id=f"{INSTAGRAM}:id/avatar_image_view", bounds=(40, 200, 200, 360)),
                Element(desc="Reels", resource_id=f"{INSTAGRAM}:id/clips_tab", bounds=(440, 2200, 640, 2360)),
                Element(desc="Profile", resource_id=f"{INSTAGRAM}:id/profile_tab", bounds=(860, 2200, 1060, 2360)),
            ],
        ),
        (
            "youtube",
            YOUTUBE,
            [
                Element(desc="Home", resource_id=f"{YOUTUBE}:id/pivot_bar", bounds=(0, 2200, 200, 2360)),
                Element(desc="Shorts", resource_id=f"{YOUTUBE}:id/pivot_bar", bounds=(220, 2200, 420, 2360)),
                Element(desc="Subscriptions", resource_id=f"{YOUTUBE}:id/pivot_bar", bounds=(640, 2200, 840, 2360)),
            ],
        ),
    ],
)
def test_all_three_posters_open_collapse_notification_shade_mid_loop(
    platform: str,
    pkg: str,
    home_els: list[Element],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    phone = _ShadePhone(focus="mCurrentFocus=Window{u11 app/Main}", policy="isStatusBarKeyguard=false")
    phone.fore_app = lambda: (pkg, 11)  # type: ignore[method-assign]
    screen = _ToggleShadeScreen(_shade_elements(), home_els, phone)
    monkeypatch.setattr("robotapp.post.permissions.grant_all", lambda *_a, **_k: None)
    monkeypatch.setattr("robotapp.post.tiktok.time.sleep", lambda _s: None)
    monkeypatch.setattr("robotapp.post.instagram.time.sleep", lambda _s: None)
    monkeypatch.setattr("robotapp.post.youtube.time.sleep", lambda _s: None)

    if platform == "tiktok":
        poster = TikTokPoster(phone, screen, None, "job-shade", package=pkg, user=11)  # type: ignore[arg-type]
    elif platform == "instagram":
        poster = InstagramPoster(phone, screen, None, "job-shade", package=pkg, user=11)  # type: ignore[arg-type]
    else:
        poster = YouTubePoster(phone, screen, None, "job-shade", package=pkg, user=11)  # type: ignore[arg-type]

    poster._open()
    assert "cmd statusbar collapse" in phone.shell_calls
