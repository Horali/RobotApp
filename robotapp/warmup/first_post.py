"""Read native first-post evidence inside the existing guarded warmup session."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

from ..errors import NeedsHuman
from .base import SessionCutoff, filter_app_elements
from .instagram import reel_metadata
from .plan import norm_handle, stable_target_id

log = logging.getLogger("robotapp")

FEED_TABS = {"instagram": "Reels", "tiktok": "For You", "youtube": "Shorts"}
IG_STATUS_ROWS = (
    "removed content", "what can't be recommended", "features you can't use", "monetization",
)
EMPTY_LIKES = {
    "instagram": ("no likes", "no likes yet", "you haven't liked any posts yet"),
    "tiktok": ("no liked videos", "videos you like will appear here"),
}
VIDEO_TILE = re.compile(r"^(?:(?:reel|video)(?: by| at|,|:)|play video\b)", re.I)


def _words(text: str) -> str:
    return " ".join(text.casefold().replace("\u2019", "'").split())


def account_health(platform: str, elements) -> str:
    labels = {_words(value) for e in elements for value in (e.text, e.desc) if value}
    title = "account status" if platform == "instagram" else "account check"
    if title not in labels:
        return ""
    if labels.intersection({"account restricted", "restrictions found", "issues found", "violations found",
                            "your account is not in good standing", "your account can't be recommended"}):
        return "restricted"
    if labels.intersection({"no issues found", "no restrictions", "no restrictions found",
                            "your account is in good standing"}):
        return "clean"
    if platform == "instagram":
        # All four category rows must carry an explicit status. A category label alone is ambiguous.
        for row in IG_STATUS_ROWS:
            if labels.intersection({f"{row}, issue found", f"{row}, restricted", f"{row}, warning"}):
                return "restricted"
        if all(labels.intersection({f"{row}, no issues", f"{row}, no issues found", f"{row}, green checkmark"})
               for row in IG_STATUS_ROWS):
            return "clean"
    return ""


def feed_sample(read, advance, *, limit: int = 20, retries: int = 0, pause=None) -> list[dict]:
    """Read consecutive items. Retry the same item before ending an unreadable sample."""
    out = []
    seen = set()
    for index in range(limit):
        if index and not advance():
            break
        for attempt in range(retries + 1):
            item = read()
            if item is not None and item["id"] not in seen:
                break
            if attempt < retries and pause is not None:
                pause()
        else:
            break
        seen.add(item["id"])
        out.append(item)
    return out


class PhoneGateReader:
    def __init__(self, worker):
        self.worker = worker
        self.driver = worker.driver
        self.platform = worker.spec.platform
        self.screen = worker.screen

    def read(self):
        elements = self.screen.elements()
        self.driver.check_environment(elements)
        return filter_app_elements(elements)

    def tap(self, *labels, in_band=None, resource_suffix="") -> bool:
        for el in self.read():
            if not el.enabled or (in_band and not in_band(el)):
                continue
            if any(el.says(label) for label in labels) or (resource_suffix and el.resource_id.endswith(resource_suffix)):
                if self.driver.safe_tap(el):
                    self.driver.pause(1.5)
                    return True
        return False

    def scroll_to(self, label: str, page_title: str) -> bool:
        for attempt in range(3):
            if self.tap(label):
                return True
            if attempt == 2 or not any(e.says(page_title) for e in self.read()):
                return False
            self.driver.swipe_next_feed_item()
        return False

    def profile(self) -> bool:
        self.driver.check_environment()
        self.worker.poster._back_to_feed()
        self.driver.check_environment()
        if not self.worker.poster._tap_nav("Profile"):
            return False
        self.driver.pause(1.5)
        elements = self.read()
        if self.platform == "tiktok":
            height = self.screen.size()[1]
            if any(e.enabled and e.says("Profile menu") and e.center[1] < height * 0.25 for e in elements):
                return True
        return any(e.says("Edit profile") for e in elements)

    def feed(self) -> list[dict]:
        self.driver.check_environment()
        self.worker.poster._back_to_feed()
        height = self.screen.size()[1]
        if self.platform == "tiktok":
            band = lambda e: 0 < e.center[1] < height * 0.24
        else:
            band = lambda e: e.center[1] > height * 0.84
        if not self.tap(FEED_TABS[self.platform], in_band=band):
            return []

        def read_item():
            elements = self.read()
            if self.platform == "tiktok" and not self.worker._on_foryou(elements):
                return None
            if self.platform == "instagram":
                creator, caption = reel_metadata(elements)
                if not creator:
                    return None
                return {"id": stable_target_id(self.platform, creator, caption),
                        "text": f"{creator} {caption}".strip()}
            key, text = self.metadata(elements)
            return {"id": key, "text": text} if key else None

        def advance():
            self.driver.check_environment()
            self.driver.swipe_next_feed_item()
            return True

        if self.platform == "instagram":
            return feed_sample(read_item, advance, retries=3, pause=lambda: self.driver.sleep(0.65))
        return feed_sample(read_item, advance)

    def metadata(self, elements) -> tuple[str, str]:
        if self.platform == "youtube":
            creator, caption = self.worker._extract_shorts_meta(elements)
        else:
            creator, caption = self.worker._extract_meta(elements)
        if not creator or not caption:
            return "", ""
        return stable_target_id(self.platform, creator, caption), f"{creator} {caption}"

    def likes(self, expected: list[str]) -> dict:
        if len(expected) < 2 or not self.profile():
            return {}
        if self.platform == "instagram":
            if not self.tap("Options", "Menu", "Settings and activity",
                            resource_suffix=":id/action_bar_button_action"):
                return {}
            entered = self.tap("Your activity") and (
                self.tap("Likes") or (self.tap("Interactions") and self.tap("Likes"))
            )
        else:
            entered = self.tap("Liked videos", "Liked", "Likes tab")
        if not entered:
            return {}

        elements = self.read()
        if any(e.says(text) for e in elements for text in EMPTY_LIKES[self.platform]):
            return {"empty": True}
        # Inspect only clearly identified video tiles. Missing metadata or deeper tiles need a person.
        tiles = sorted({e.bounds for e in elements if e.enabled and e.clickable and e.area > 0
                        and any(VIDEO_TILE.search(value.strip()) for value in (e.text, e.desc))},
                       key=lambda b: (b[1], b[0]))
        found = set()
        for bounds in tiles[:8]:
            tile = next((e for e in self.read() if e.bounds == bounds and e.clickable
                         and any(VIDEO_TILE.search(value.strip()) for value in (e.text, e.desc))), None)
            if tile is None or not self.driver.safe_tap(tile):
                break
            self.driver.pause(1.2)
            key, _ = self.metadata(self.read())
            if key in expected:
                found.add(key)
            self.screen.press_back()
            self.driver.pause(0.9)
            if found == set(expected):
                break
        return {"observed": sorted(found)}

    def health(self) -> str:
        if not self.profile():
            return ""
        if self.platform == "instagram":
            if not self.tap("Options", "Menu", "Settings and activity",
                            resource_suffix=":id/action_bar_button_action"):
                return ""
            if not self.scroll_to("Account Status", "Settings and activity"):
                return ""
        else:
            height = self.screen.size()[1]
            entered = self.tap("Profile menu", "Menu", "More options",
                               in_band=lambda e: e.center[1] < height * 0.25)
            if not entered or not self.tap("TikTok Studio"):
                return ""
            if not self.scroll_to("Account check", "TikTok Studio"):
                return ""
        return account_health(self.platform, self.read())


def collect(worker, expected_likes: list[str]) -> dict:
    """Protocol 1 evidence. Stop conditions from the warmup driver still apply."""
    actual = norm_handle(worker.driver.handle or "")
    expected = norm_handle(worker.spec.account_handle)
    if not actual or (expected and actual != expected):
        return {}
    reader = PhoneGateReader(worker)
    checks = {"feed": reader.feed}
    if reader.platform != "youtube":
        checks.update(likes=lambda: reader.likes(expected_likes), health=reader.health)
    evidence = {}
    for name, check in checks.items():
        try:
            value = check()
        except (NeedsHuman, SessionCutoff):
            raise
        except Exception as exc:  # the other readers can still provide evidence
            log.info("first-post %s read failed (%s)", name, type(exc).__name__)
            value = None
        evidence[name] = {"value": value, "checked_at": datetime.now(timezone.utc).isoformat()}
    return evidence
