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
        self.tapped_like_count = False
        self.saved = False
        self.subscribed = False
        self.followed = False
        self.comment_liked = False
        self.posted_comments: list[str] = []
        self.profile_saved: dict[str, str] = {}
        self.item_idx = 0
        self.niche_word = (spec.search_queries[0] if spec.search_queries else "Jynxzi").split()[0]
        self._last_typed = ""

    def elements(self) -> list[Element]:
        self.current = self._build()
        self.last_xml = self.dump_xml()
        return self.current

    def tap(self, element: Element) -> None:
        super().tap(element)
        label = (element.text or element.desc or "").strip().lower()
        if element.resource_id.endswith(":id/like_count"):
            self.tapped_like_count = True
            return
        if "like comment" in label or "like this comment" in label:
            self.comment_liked = True
            return
        if self.state == "photo_picker" and "tile" in label:
            self.state = "photo_confirm"
            return
        if label in ("save", "done", "next") and self.state in ("edit_name", "edit_bio", "yt_edit_name", "yt_edit_desc", "photo_confirm"):
            if self.state in ("edit_name", "yt_edit_name") and self._last_typed:
                self.profile_saved["name"] = self._last_typed
            elif self.state in ("edit_bio", "yt_edit_desc") and self._last_typed:
                self.profile_saved["bio"] = self._last_typed
            elif self.state == "photo_confirm":
                self.profile_saved["avatar"] = "saved"
            self.state = "edit_channel" if self.spec.platform == "youtube" else "edit_profile"
            return
        if label == "profile":
            self.state = "profile"
        elif label == "you":
            self.state = "you"
        elif label == "view channel":
            self.state = "channel"
        elif label == "edit channel":
            self.state = "edit_channel"
        elif label == "edit profile":
            self.state = "edit_profile"
        elif element.resource_id.endswith(":id/full_name") or (self.state == "edit_profile" and label == "name") or label == "edit name":
            self.state = "yt_edit_name" if self.spec.platform == "youtube" else "edit_name"
        elif element.resource_id.endswith(":id/bio") or (self.state == "edit_profile" and label == "bio") or label == "edit description":
            self.state = "yt_edit_desc" if self.spec.platform == "youtube" else "edit_bio"
        elif any(w in label for w in ("edit picture", "change photo", "update profile photo", "update channel banner")):
            self.state = "photo_sheet"
        elif any(w in label for w in ("choose from library", "select from gallery", "choose from your photos")):
            self.state = "photo_picker"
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
        elif self.state == "comments" and label in ("send", "post") and self._last_typed:
            self.posted_comments.append(self._last_typed)
        elif " profile" in label:
            self.state = "creator_profile"
        elif "comment" in label or "join the conversation" in label:
            self.state = "comments"

    def type_text(self, text: str, min_ms: int = 40, max_ms: int = 110, index: int = 0) -> None:
        super().type_text(text, min_ms, max_ms, index)
        self._last_typed = text
        self.state = "results"

    def set_text(self, text: str) -> None:
        super().set_text(text)
        self._last_typed = text
        if self.state == "search":
            self.state = "results"

    def press_back(self) -> None:
        super().press_back()
        if self.state in ("edit_name", "edit_bio", "photo_sheet", "photo_picker", "photo_confirm"):
            self.state = "edit_channel" if self.spec.platform == "youtube" else "edit_profile"
        elif self.state == "edit_channel":
            self.state = "channel"
        elif self.state in ("edit_profile", "channel"):
            self.state = "profile" if self.spec.platform != "youtube" else "you"
        elif self.state in ("comments", "creator_profile", "profile", "you"):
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
        self.posted_comments.clear()

    def _build(self) -> list[Element]:
        h_name = "@" + (self.spec.account_handle.lstrip("@") or "testbrand")
        if self.state == "photo_sheet":
            return [
                Element(text="Choose from library", bounds=(40, 1440, 1040, 1580), clickable=True),
                Element(text="Select from gallery", bounds=(40, 1600, 1040, 1740), clickable=True),
                Element(text="Choose from your photos", bounds=(40, 1760, 1040, 1900), clickable=True),
            ]
        if self.state == "photo_picker":
            return [
                Element(desc="Recent photo tile", bounds=(40, 500, 340, 800), clickable=True),
            ]
        if self.state == "photo_confirm":
            return [
                Element(text="Done", bounds=(860, 120, 1040, 220), clickable=True),
                Element(text="Save", bounds=(860, 230, 1040, 330), clickable=True),
            ]
        if self.state in ("edit_name", "edit_bio"):
            return [
                Element(text="", bounds=(48, 360, 1032, 560), clickable=True),
                Element(desc="Done", resource_id="com.instagram.android:id/action_bar_button_action", bounds=(888, 120, 1056, 260), clickable=True),
                Element(text="Save", bounds=(860, 130, 1030, 240), clickable=True),
            ]
        if self.state == "yt_edit_name":
            return [
                Element(text=self.profile_saved.get("name", "Old"), bounds=(72, 1496, 1008, 1640), clickable=True),
                Element(desc="Save", bounds=(60, 2035, 1020, 2155), clickable=True),
            ]
        if self.state == "yt_edit_desc":
            return [
                Element(text=self.profile_saved.get("bio", ""), bounds=(48, 300, 1032, 1600), clickable=True),
                Element(desc="Save", bounds=(780, 120, 1020, 240), clickable=True),
            ]
        if self.state == "edit_profile":
            return [
                Element(text="Edit profile", bounds=(200, 140, 520, 220)),
                Element(text="Edit picture or avatar", resource_id="com.instagram.android:id/change_avatar_button", bounds=(300, 570, 760, 690), clickable=True),
                Element(text="Change photo", bounds=(320, 420, 740, 530), clickable=True),
                Element(text="Name", resource_id="com.instagram.android:id/full_name", bounds=(48, 710, 1032, 870), clickable=True),
                Element(text="Bio", resource_id="com.instagram.android:id/bio", bounds=(48, 1290, 1032, 1460), clickable=True),
            ]
        if self.state == "channel":
            return [
                Element(text=self.profile_saved.get("name") or h_name.lstrip("@"), bounds=(200, 320, 550, 385)),
                Element(text=h_name, bounds=(200, 390, 550, 435)),
                Element(desc="Edit channel", bounds=(860, 320, 1020, 440), clickable=True),
            ]
        if self.state == "edit_channel":
            return [
                Element(text="Edit channel", bounds=(180, 139, 507, 220)),
                Element(desc="Update channel banner", bounds=(921, 270, 1065, 414), clickable=True),
                Element(desc="Update profile photo", bounds=(468, 336, 612, 480), clickable=True),
                Element(desc="Edit name", bounds=(0, 564, 1080, 744), clickable=True),
                Element(desc="Edit description", bounds=(0, 1296, 1080, 1476), clickable=True),
            ]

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
                    Element(text=f"@creator{self.item_idx}", bounds=(200, 400, 600, 460)),
                    Element(text="Followers", bounds=(400, 500, 600, 560)),
                    Element(text=label, bounds=(300, 620, 650, 710), clickable=True),
                ]
            if self.state == "results":
                return [
                    Element(text="Videos", bounds=(200, 260, 400, 330), clickable=True),
                    Element(text=f"{self.niche_word} highlight clip #{self.item_idx}", bounds=(40, 560, 500, 1200), clickable=True),
                ]
            if self.state == "comments":
                rendered = [
                    Element(text=c, bounds=(80, 900 + i * 90, 900, 980 + i * 90))
                    for i, c in enumerate(self.posted_comments)
                ]
                return rendered + [
                    Element(desc="Like comment", bounds=(920, 1200, 1040, 1320), clickable=True),
                    Element(text="Add comment...", resource_id="com.zhiliaoapp.musically:id/erj", bounds=(60, 2100, 800, 2200), clickable=True),
                    Element(text="Send", bounds=(860, 2100, 1020, 2200), clickable=True),
                ]
            return [
                Element(text="For You", bounds=(700, 120, 900, 240)),
                Element(text="Following", bounds=(500, 120, 700, 240)),
                Element(desc="Search", resource_id="com.zhiliaoapp.musically:id/kf7", bounds=(920, 120, 1060, 240), clickable=True),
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
                    Element(text="Reels", bounds=(216, 2280, 432, 2420), clickable=True),
                ]
            if self.state == "results":
                return [
                    Element(text="Reels", bounds=(200, 260, 420, 330), clickable=True),
                    Element(text=f"{self.niche_word} reel #{self.item_idx}", bounds=(40, 560, 500, 1200), clickable=True),
                ]
            if self.state == "comments":
                rendered = [
                    Element(text=c, bounds=(80, 900 + i * 90, 900, 980 + i * 90))
                    for i, c in enumerate(self.posted_comments)
                ]
                return rendered + [
                    Element(desc="Tap to like comment", bounds=(912, 1308, 1060, 1450), clickable=True),
                    Element(text="Join the conversation…", resource_id="com.instagram.android:id/layout_comment_thread_edittext_multiline", bounds=(60, 2100, 800, 2200), clickable=True),
                    Element(desc="Post", resource_id="com.instagram.android:id/layout_comment_thread_post_button_icon", bounds=(860, 2100, 1020, 2200), clickable=True),
                ]
            return [
                Element(desc="Instagram Home Feed", bounds=(300, 140, 700, 240)),
                Element(text="Your story", bounds=(40, 500, 220, 580)),
                Element(desc="Like number is 4175. View likes", resource_id="com.instagram.android:id/like_count", bounds=(924, 1350, 1056, 1420), clickable=True),
                Element(desc="Like" if not self.liked else "Liked", resource_id="com.instagram.android:id/like_button", bounds=(900, 1220, 1060, 1350), clickable=True),
                Element(desc="Comment number is 30. View comments", resource_id="com.instagram.android:id/comment_count", bounds=(924, 1590, 1056, 1650), clickable=True),
                Element(desc="Comment", resource_id="com.instagram.android:id/comment_button", bounds=(900, 1450, 1060, 1590), clickable=True),
                Element(desc="Save", resource_id="com.instagram.android:id/save_button", bounds=(900, 1660, 1060, 1790), clickable=True),
                Element(text=f"creator{self.item_idx}\xa0", resource_id="com.instagram.android:id/clips_author_username", bounds=(40, 1850, 400, 1920)),
                Element(text=f"{self.niche_word} reel clip #{self.item_idx}", bounds=(40, 1940, 820, 2060)),
                Element(text="Follow" if not self.followed else "Following", resource_id="com.instagram.android:id/inline_follow_button", bounds=(420, 1850, 620, 1920), clickable=True),
                Element(text="Home", bounds=(0, 2280, 216, 2420), clickable=True),
                Element(text="Reels", bounds=(216, 2280, 432, 2420), clickable=True),
                Element(desc="Search and explore", bounds=(648, 2280, 864, 2420), clickable=True),
                Element(text="Profile", bounds=(864, 2280, 1080, 2420), clickable=True),
            ]

        # youtube
        if self.state == "you":
            return [
                Element(text="View channel", bounds=(200, 320, 500, 385), clickable=True),
                Element(text=h_name, bounds=(200, 390, 550, 435)),
                Element(text=self.profile_saved.get("name") or h_name.lstrip("@"), bounds=(200, 440, 550, 490)),
                Element(desc="Home", bounds=(0, 2200, 270, 2340), clickable=True),
                Element(desc="Shorts", bounds=(270, 2200, 540, 2340), clickable=True),
                Element(desc="Search", bounds=(936, 108, 1080, 252), clickable=True),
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
            rendered = [
                Element(text=c, bounds=(80, 860 + i * 90, 900, 940 + i * 90))
                for i, c in enumerate(self.posted_comments)
            ]
            return rendered + [
                Element(desc="Like this comment", bounds=(120, 1100, 260, 1220), clickable=True),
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
