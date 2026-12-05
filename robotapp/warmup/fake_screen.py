"""Scripted FakeScreen for ``robot --fake warmup`` integration tests."""

from __future__ import annotations

from ..fake import FakeScreen
from ..ui import Element
from .base import WarmupSpec


class FakeWarmupScreen(FakeScreen):
    """Dynamic screen responding to taps and swipes for TikTok, Instagram, and YouTube warmup."""

    def __init__(self, spec: WarmupSpec) -> None:
        super().__init__()
        self.spec = spec
        self.state = "home"
        self.liked = False
        self.saved = False
        self.subscribed = False
        self.followed = False
        self.item_idx = 0
        self.niche_word = (spec.search_queries[0] if spec.search_queries else "Jynxzi").split()[0]

    def elements(self) -> list[Element]:
        self.current = self._build()
        self.last_xml = self.dump_xml()
        return self.current

    def tap(self, element: Element) -> None:
        super().tap(element)
        label = (element.text or element.desc or "").strip().lower()
        if label == "profile":
            self.state = "profile"
        elif label == "you":
            self.state = "you"
        elif label in ("home", "for you"):
            self.state = "home"
        elif label == "reels":
            self.state = "reels"
        elif label == "shorts":
            self.state = "shorts"
        elif "search" in label:
            self.state = "search"
        elif label in ("videos",):
            self.state = "results"
        elif "result" in label or "gaming" in label or self.niche_word.lower() in label:
            self.state = "watch"
        elif "like" in label:
            self.liked = True
        elif "favorite" in label or label == "save" or "bookmark" in label:
            self.saved = True
        elif label == "subscribe" or label.startswith("subscribe to"):
            self.subscribed = True
        elif label in ("follow", "follow back"):
            self.followed = True
        elif " profile" in label:
            self.state = "creator_profile"
        elif "comment" in label:
            self.state = "comments"

    def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110, index: int = 0) -> None:
        super().type_text(text, min_ms, max_ms, index)
        self.state = "results"

    def set_text(self, text: str) -> None:
        super().set_text(text)
        if self.state == "search":
            self.state = "results"

    def press_back(self) -> None:
        super().press_back()
        if self.state in ("comments", "creator_profile", "profile", "you"):
            self.state = "reels" if self.spec.platform == "instagram" else ("shorts" if self.spec.platform == "youtube" else "home")
        elif self.state in ("watch", "results", "search"):
            self.state = "home"

    def swipe_curve(self, plan) -> None:
        super().swipe_curve(plan)
        self.item_idx += 1
        self.liked = False
        self.saved = False
        self.subscribed = False
        self.followed = False

    def _build(self) -> list[Element]:
        h_name = "@" + (self.spec.account_handle.lstrip("@") or "testbrand")
        if self.spec.platform == "tiktok":
            if self.state == "profile":
                return [
                    Element(text="Edit profile", bounds=(100, 700, 400, 780), clickable=True),
                    Element(text="Followers", bounds=(400, 500, 600, 560)),
                    Element(text=h_name, bounds=(200, 400, 600, 460)),
                    Element(text="Home", bounds=(0, 2200, 216, 2340), clickable=True),
                ]
            if self.state == "creator_profile":
                label = "Following" if self.followed else "Follow"
                return [
                    Element(text="Followers", bounds=(400, 500, 600, 560)),
                    Element(text=label, bounds=(300, 620, 650, 710), clickable=True),
                ]
            if self.state == "results":
                return [
                    Element(text="Videos", bounds=(200, 260, 400, 330), clickable=True),
                    Element(text=f"{self.niche_word} highlight clip #{self.item_idx}", bounds=(40, 560, 500, 1200), clickable=True),
                ]
            if self.state == "comments":
                return [
                    Element(text="Add comment...", bounds=(60, 2100, 800, 2200), clickable=True),
                    Element(text="Send", bounds=(860, 2100, 1020, 2200), clickable=True),
                ]
            return [
                Element(text="For You", bounds=(700, 120, 900, 240)),
                Element(text="Following", bounds=(500, 120, 700, 240)),
                Element(desc="Search", bounds=(920, 120, 1060, 240), clickable=True),
                Element(desc=f"creator{self.item_idx} profile", bounds=(900, 1100, 1060, 1220), clickable=True),
                Element(desc="Like video", bounds=(900, 1280, 1060, 1440), clickable=True),
                Element(desc="Read or add comments", bounds=(900, 1460, 1060, 1620), clickable=True),
                Element(desc="Add or remove this video from Favorites.", bounds=(900, 1640, 1060, 1800), clickable=False),
                Element(text=f"creator{self.item_idx}", resource_id="com.zhiliaoapp.musically:id/title", bounds=(40, 1950, 450, 2020)),
                Element(text=f"{self.niche_word} clutch moment #{self.item_idx}", resource_id="com.zhiliaoapp.musically:id/desc", bounds=(40, 2030, 820, 2150)),
                Element(text="Home", bounds=(0, 2200, 216, 2340), clickable=True),
                Element(text="Profile", bounds=(864, 2200, 1080, 2340), clickable=True),
            ]

        if self.spec.platform == "instagram":
            if self.state == "profile":
                return [
                    Element(text="Edit profile", bounds=(100, 700, 400, 780), clickable=True),
                    Element(text="Followers", bounds=(400, 500, 600, 560)),
                    Element(text=h_name, bounds=(200, 350, 600, 420)),
                    Element(text="Home", bounds=(0, 2280, 216, 2420), clickable=True),
                ]
            if self.state == "results":
                return [
                    Element(text="Reels", bounds=(200, 260, 420, 330), clickable=True),
                    Element(text=f"{self.niche_word} reel #{self.item_idx}", bounds=(40, 560, 500, 1200), clickable=True),
                ]
            if self.state == "comments":
                return [
                    Element(text="Add a comment...", bounds=(60, 2100, 800, 2200), clickable=True),
                    Element(text="Post", bounds=(860, 2100, 1020, 2200), clickable=True),
                ]
            return [
                Element(desc="Instagram Home Feed", bounds=(300, 140, 700, 240)),
                Element(text="Your story", bounds=(40, 500, 220, 580)),
                Element(desc="Like" if not self.liked else "Liked", bounds=(900, 1300, 1060, 1450), clickable=True),
                Element(desc="Comment", bounds=(900, 1470, 1060, 1620), clickable=True),
                Element(desc="Save", bounds=(900, 1640, 1060, 1790), clickable=True),
                Element(text=f"creator{self.item_idx}", bounds=(40, 1850, 400, 1920)),
                Element(text=f"{self.niche_word} reel clip #{self.item_idx}", bounds=(40, 1940, 820, 2060)),
                Element(text="Follow" if not self.followed else "Following", bounds=(420, 1850, 620, 1920), clickable=True),
                Element(text="Home", bounds=(0, 2280, 216, 2420), clickable=True),
                Element(text="Reels", bounds=(216, 2280, 432, 2420), clickable=True),
                Element(desc="Search and explore", bounds=(648, 2280, 864, 2420), clickable=True),
                Element(text="Profile", bounds=(864, 2280, 1080, 2420), clickable=True),
            ]

        # youtube
        if self.state == "you":
            return [
                Element(text="View channel", bounds=(200, 320, 500, 390), clickable=True),
                Element(text=h_name.lstrip("@"), bounds=(200, 420, 550, 490)),
                Element(desc="Home", bounds=(0, 2200, 270, 2340), clickable=True),
            ]
        if self.state == "results":
            return [
                Element(text=f"{self.niche_word} highlights 2:15", bounds=(40, 540, 1040, 1180), clickable=True),
            ]
        if self.state == "watch":
            return [
                Element(text=f"{self.niche_word} stream best moment", bounds=(40, 680, 960, 760)),
                Element(text=f"Creator{self.item_idx}", bounds=(40, 780, 450, 850)),
                Element(desc="like this video", bounds=(60, 900, 260, 980), clickable=True),
                Element(text="Subscribe" if not self.subscribed else "Subscribed", bounds=(700, 780, 980, 860), clickable=True),
                Element(text="Comments", bounds=(40, 1040, 980, 1180), clickable=True),
            ]
        if self.state == "comments":
            return [
                Element(text="Add a comment...", bounds=(60, 2100, 800, 2200), clickable=True),
                Element(text="Send", bounds=(860, 2100, 1020, 2200), clickable=True),
            ]
        return [
            Element(desc="Home", bounds=(0, 2200, 270, 2340), clickable=True),
            Element(desc="Shorts", bounds=(270, 2200, 540, 2340), clickable=True),
            Element(desc="You", bounds=(810, 2200, 1080, 2340), clickable=True),
            Element(desc="Search", bounds=(936, 108, 1080, 252), clickable=True),
            Element(text=f"@creator{self.item_idx}", bounds=(40, 1840, 420, 1910)),
            Element(text=f"{self.niche_word} short #{self.item_idx}", bounds=(40, 1920, 820, 2040)),
            Element(desc="Like this video", bounds=(900, 1300, 1060, 1450), clickable=True),
            Element(text="Subscribe" if not self.subscribed else "Subscribed", bounds=(440, 1840, 700, 1910), clickable=True),
            Element(desc="View comments", bounds=(900, 1500, 1060, 1650), clickable=True),
        ]
