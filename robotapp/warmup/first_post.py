"""Read native first-post evidence inside the existing guarded warmup session."""

from __future__ import annotations

import hashlib
import logging
import os
import re
from datetime import datetime, timezone

from ..adb import AdbLinkLostError, AdbPhone
from ..errors import NeedsHuman, NonRecoverableStop, RobotError
from ..fake import FakePhone
from ..window import LockHeld, OutsideWindow
from .base import SessionCutoff, _is_fatal_stop, filter_app_elements
from .feed_enrich import _has_ad_or_search, enrich_feed_niche
from .instagram import reel_metadata
from .niche_extract import extract_niche_signals
from .plan import is_own_account, norm_handle, stable_target_id

log = logging.getLogger("robotapp")

S11_GATE_REPAIRS_ENV = "ROBOTAPP_S11_GATE_REPAIRS"

FEED_TABS = {"instagram": "Reels", "tiktok": "For You", "youtube": "Shorts"}
REFRESH_BOTTOM_TABS = {
    "tiktok": (("Home",), (":id/nav_home",)),
    "instagram": (("Reels",), (":id/clips_tab",)),
    "youtube": (("Shorts",), ()),
}
IG_STATUS_ROWS = (
    "removed content", "what can't be recommended", "features you can't use", "monetization",
)
EMPTY_LIKES = {
    "instagram": ("no likes", "no likes yet", "you haven't liked any posts yet"),
    "tiktok": ("no liked videos", "videos you like will appear here"),
}
TT_STUDIO_CHROME = frozenset({"tiktok studio", "settings", "posts", "live", "back", "navigate up"})
TT_STUDIO_PROMO = frozenset({"join now", "more ways to get paid", "start creating", "get started"})
TT_STUDIO_TOOLS = frozenset({"account check", "more tools", "analytics", "creator tools", "view all"})
TT_STUDIO_BODY = frozenset({"inspiration", "topics", "creators"})
TT_DRAWER_MARKERS = frozenset({"balance", "activity center", "settings and privacy", "your qr code", "profile menu"})
VIDEO_TILE = re.compile(r"^(?:(?:reel|video)(?: by| at|,|:)|play video\b)", re.I)


def _words(text: str) -> str:
    return " ".join(text.casefold().replace("\u2019", "'").split())


def _captionless_image_token(elements, image_reason: str, image_dhash: str = "") -> str:
    """Stable per-clip ID basis for captionless image-rescued items without leaking image_reason into text."""
    clean_hash = (image_dhash or "").strip()
    if clean_hash:
        return f"img:{clean_hash}"
    parts = [
        f"{getattr(e, 'resource_id', '')}|{getattr(e, 'text', '')}|{getattr(e, 'desc', '')}|{getattr(e, 'bounds', '')}"
        for e in (elements or ())
        if getattr(e, "text", "") or getattr(e, "desc", "") or getattr(e, "resource_id", "")
    ]
    digest = hashlib.sha256(f"{image_reason}|{'#'.join(parts)}".encode("utf-8")).hexdigest()[:16]
    return f"img:{digest}"


def _tiktok_studio_state(elements) -> str:
    labels = {_words(v) for e in elements for v in (e.text, e.desc) if v and v.strip()}
    if labels & TT_DRAWER_MARKERS:
        return "off_surface"
    if "tiktok studio" not in labels:
        return "off_surface"
    body = labels - TT_STUDIO_CHROME
    if body & TT_STUDIO_TOOLS:
        return "ready"
    if body & TT_STUDIO_PROMO:
        return "promo"
    return "ready" if body & TT_STUDIO_BODY else "loading"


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


def feed_sample(
    read,
    advance,
    *,
    limit: int = 20,
    retries: int = 0,
    pause=None,
    retry_advance: int = 0,
) -> list[dict]:
    """Read consecutive items. Retry transient reads or snapped-back swipes before ending."""
    out: list[dict] = []
    seen: set[str] = set()
    for index in range(limit):
        if index and not advance():
            break
        item = None
        for adv_try in range(retry_advance + 1):
            if adv_try > 0 and not advance():
                item = None
                break
            same_as_last = bool(out)
            for attempt in range(retries + 1):
                item = read()
                if item is not None and item["id"] not in seen:
                    break
                same_as_last = same_as_last and item is not None and item["id"] == out[-1]["id"]
                if attempt < retries and pause is not None:
                    pause()
            else:
                if same_as_last and adv_try < retry_advance:
                    continue
                item = None
            break
        if item is None:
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
        self._gate_repairs = os.environ.get(S11_GATE_REPAIRS_ENV) == "1"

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

    def scroll_to(self, label: str, page_title: str, *, guard=None, read_page=None) -> bool:
        read_page = read_page or self.read
        for attempt in range(3):
            elements = read_page()
            if guard is not None and not guard(elements):
                return False
            for el in elements:
                if el.enabled and el.says(label) and self.driver.safe_tap(el):
                    self.driver.pause(1.5)
                    return True
            if attempt == 2 or not any(e.says(page_title) for e in elements):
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
        if any(e.says("Edit profile") for e in elements):
            return True
        if self.platform != "tiktok" or not self._gate_repairs:
            return False
        height = self.screen.size()[1]
        expected = norm_handle(self.worker.spec.account_handle)
        has_handle = expected and any(
            e.text.strip().startswith("@") and norm_handle(e.text) == expected and e.center[1] < height * 0.4
            for e in elements
        )
        return bool(has_handle and any(
            e.enabled and e.says("Profile menu") and 0 < e.center[1] < height * 0.25 for e in elements
        ))

    def feed(self) -> list[dict]:
        self.driver.check_environment()
        self.worker.poster._back_to_feed()
        height = self.screen.size()[1]
        repair_ig = self.platform == "instagram" and self._gate_repairs
        live_enrich = isinstance(getattr(self.worker, "phone", None), AdbPhone) and not getattr(
            self.worker.spec, "test_mode", False
        )
        if self.platform == "tiktok":
            band = lambda e: 0 < e.center[1] < height * 0.24
        else:
            band = lambda e: e.center[1] > height * 0.84
        if not self.tap(FEED_TABS[self.platform], in_band=band):
            if not (
                self.platform == "youtube"
                and live_enrich
                and any(
                    e.resource_id.endswith((":id/reel_watch_fragment_root", ":id/reel_watch_player"))
                    for e in self.read()
                )
            ):
                return []
        brand_ref = self.driver.brand_ref() if hasattr(self.driver, "brand_ref") else ""
        extra_kw = getattr(self.worker.spec, "niche_keywords", None)
        learned_handles = getattr(self.driver, "_learned_handles", None)
        deadline = getattr(self.worker.spec, "must_finish_by", None)
        wall_clock = getattr(self.driver, "wall_clock", None)

        def read_item():
            elements = self.read()
            if not elements:
                return None
            if _has_ad_or_search(elements):
                return None
            if self.platform == "tiktok":
                if not self.worker._on_foryou(elements):
                    return None
                if hasattr(self.worker, "_tiktok_live_kind") and self.worker._tiktok_live_kind(elements):
                    return None
                if hasattr(self.worker, "_is_ad_or_live") and self.worker._is_ad_or_live(elements):
                    return None
            spec_obj = getattr(self.worker, "spec", None)
            own_handles = set(getattr(spec_obj, "own_handles", ()) or ())
            if getattr(spec_obj, "account_handle", ""):
                own_handles.add(str(spec_obj.account_handle))
            if repair_ig:
                creator, caption = reel_metadata(elements)
                if not creator or (own_handles and is_own_account(creator, own_handles)):
                    return None
                enriched = enrich_feed_niche(
                    self.platform,
                    self.screen,
                    elements,
                    brand=brand_ref,
                    creator=creator,
                    caption=caption,
                    extra_keywords=extra_kw,
                    learned_handles=learned_handles,
                    sleep=self.driver.sleep,
                    allow_tap_expand=live_enrich,
                    allow_ocr=live_enrich,
                    allow_image_check=None if live_enrich else False,
                    deadline=deadline,
                    now=wall_clock,
                    expected_user=getattr(getattr(self.worker, "spec", None), "user", None),
                    expected_package=getattr(self.driver, "app_package", None) or None,
                )
                creator = enriched.creator or creator
                sig = enriched.signals
                image_reason = enriched.reason if enriched.source == "local_image" else ""
                image_dhash = enriched.image_dhash if enriched.source == "local_image" else ""
                caption = enriched.caption or caption or (
                    (sig.display_name or sig.audio or sig.search_topic or sig.ocr_text[:120].strip())
                    if enriched.reason
                    else ""
                )
                if not creator or (not caption and not image_reason):
                    return None
                id_caption = caption or _captionless_image_token(enriched.elements or elements, image_reason, image_dhash)
                key = stable_target_id(self.platform, creator, id_caption)
                text = f"{creator} {caption}".strip()
                return {
                    "id": key,
                    "text": text,
                    "creator": sig.primary_handle or creator,
                    "niche_text": sig.text or text,
                    "ocr_text": sig.ocr_text,
                    "image_reason": image_reason,
                }
            if self.platform == "youtube":
                raw_creator, raw_caption = self.worker._extract_shorts_meta(elements)
                if (not raw_creator or not raw_caption) and live_enrich and callable(
                    getattr(self.worker, "_extract_shorts_meta_with_ocr", None)
                ):
                    ocr_creator, ocr_caption = self.worker._extract_shorts_meta_with_ocr(elements)
                    raw_creator = raw_creator or ocr_creator
                    raw_caption = raw_caption or ocr_caption
            else:
                raw_creator, raw_caption = self.worker._extract_meta(elements)
            if not raw_creator or (own_handles and is_own_account(raw_creator, own_handles)):
                return None
            enriched = enrich_feed_niche(
                self.platform,
                self.screen,
                elements,
                brand=brand_ref,
                creator=raw_creator,
                caption=raw_caption,
                extra_keywords=extra_kw,
                learned_handles=learned_handles,
                sleep=self.driver.sleep,
                allow_tap_expand=live_enrich,
                allow_ocr=live_enrich,
                allow_image_check=None if live_enrich else False,
                deadline=deadline,
                now=wall_clock,
                expected_user=getattr(getattr(self.worker, "spec", None), "user", None),
                expected_package=getattr(self.driver, "app_package", None) or None,
            )
            sig = enriched.signals
            final_creator = enriched.creator or raw_creator
            image_reason = enriched.reason if enriched.source == "local_image" else ""
            image_dhash = enriched.image_dhash if enriched.source == "local_image" else ""
            final_caption = enriched.caption or raw_caption or (
                (sig.display_name or sig.audio or sig.search_topic or sig.ocr_text[:120].strip())
                if enriched.reason
                else ""
            )
            if not final_creator or (not final_caption and not image_reason):
                return None
            id_caption = final_caption or _captionless_image_token(
                enriched.elements or elements, image_reason, image_dhash,
            )
            key = stable_target_id(self.platform, final_creator, id_caption)
            text = f"{final_creator} {final_caption}".strip()
            return {
                "id": key,
                "text": text,
                "creator": sig.primary_handle or final_creator,
                "niche_text": sig.text or text,
                "ocr_text": sig.ocr_text,
                "image_reason": image_reason,
            }

        def advance():
            self.driver.check_environment()
            self.driver.swipe_next_feed_item()
            return True

        if repair_ig:
            return feed_sample(
                read_item, advance, retries=3, pause=lambda: self.driver.sleep(0.65), retry_advance=2,
            )
        if self.platform == "youtube" and live_enrich:
            return feed_sample(
                read_item, advance, retries=2, pause=lambda: self.driver.sleep(0.75), retry_advance=1,
            )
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
        if self.platform == "tiktok":
            _, height = self.screen.size()
            for _ in range(2):
                if any(e.says(text) for e in elements for text in EMPTY_LIKES[self.platform]):
                    break
                liked_selected = any(
                    e.selected and any(k in f"{e.text} {e.desc}".lower() for k in ("liked videos", "liked posts", "likes tab"))
                    for e in elements
                )
                other_selected = any(
                    e.selected
                    and e.bounds[1] >= int(height * 0.25)
                    and e.bounds[3] <= int(height * 0.60)
                    and any(k in f"{e.text} {e.desc}".lower() for k in ("videos", "posts", "private videos", "favorites", "ai theater"))
                    for e in elements
                )
                if liked_selected or not other_selected:
                    break
                if not self.tap("Liked videos", "Liked", "Likes tab"):
                    break
                elements = self.read()
        if any(e.says(text) for e in elements for text in EMPTY_LIKES[self.platform]):
            return {"empty": True}
        # Inspect only clearly identified video tiles. Missing metadata or deeper tiles need a person.
        use_profile_tiles = False
        tiles = sorted({e.bounds for e in elements if e.enabled and e.clickable and e.area > 0
                        and any(VIDEO_TILE.search(value.strip()) for value in (e.text, e.desc))},
                       key=lambda b: (b[1], b[0]))
        if not tiles and self.platform == "tiktok" and callable(getattr(self.worker, "_profile_tiles", None)):
            width, height = self.screen.size()
            ptiles = self.worker._profile_tiles(elements, width, height)
            tiles = sorted({e.bounds for e in ptiles}, key=lambda b: (b[1], b[0]))
            use_profile_tiles = bool(tiles)
        found = set()
        for bounds in tiles[:8]:
            cur_grid = self.read()
            if use_profile_tiles and callable(getattr(self.worker, "_profile_tiles", None)):
                width, height = self.screen.size()
                tile = next((e for e in self.worker._profile_tiles(cur_grid, width, height) if e.bounds == bounds), None)
            else:
                tile = next((e for e in cur_grid if e.bounds == bounds and e.clickable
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

    def _read_ocr(self):
        try:
            elements = self.screen.elements(force_ocr=True)
        except TypeError:
            return []
        self.driver.check_environment(elements)
        return filter_app_elements(elements)

    def _studio_elements(self, elements, *, find_account_check=False):
        state = _tiktok_studio_state(elements)
        if state == "loading" or (find_account_check and state == "ready"
                                  and not any(e.says("Account check") for e in elements)):
            return self._read_ocr() or elements
        return elements

    def health(self) -> str:
        if not self.profile():
            return ""
        if self.platform == "instagram":
            if not self.tap("Options", "Menu", "Settings and activity",
                            resource_suffix=":id/action_bar_button_action"):
                return ""
            if not self.scroll_to("Account Status", "Settings and activity"):
                return ""
            return account_health(self.platform, self.read())

        if not self._gate_repairs:
            entered = self.tap("Menu", "Settings and privacy", "More options") and self.tap("TikTok Studio")
            if not entered or not self.scroll_to("Account check", "TikTok Studio"):
                return ""
            return account_health(self.platform, self.read())
        return self._tiktok_health_with_studio_retries()

    def _tiktok_health_with_studio_retries(self) -> str:
        height = self.screen.size()[1]
        entered = self.tap("Profile menu", "Menu", "More options",
                           in_band=lambda e: 0 < e.center[1] < height * 0.25)
        if not entered or not self.tap("TikTok Studio"):
            return ""
        state = "loading"
        for poll in range(6):
            els = self.read()
            if poll == 0 and _tiktok_studio_state(els) == "off_surface" and any(
                e.enabled and e.says("TikTok Studio") for e in els
            ):
                if self.tap("TikTok Studio"):
                    els = self.read()
            state = _tiktok_studio_state(self._studio_elements(els))
            if state != "loading":
                break
            if poll < 5:
                self.driver.pause(1.5)
        if state != "ready":
            return ""
        if not self.scroll_to(
            "Account check",
            "TikTok Studio",
            guard=lambda els: _tiktok_studio_state(els) == "ready",
            read_page=lambda: self._studio_elements(self.read(), find_account_check=True),
        ):
            return ""
        for attempt in range(3):
            elements = self.read()
            result = self._tiktok_account_check_result(elements)
            if result:
                return result
            result = self._tiktok_account_check_result(self._read_ocr())
            if result:
                return result
            if attempt < 2:
                self.driver.pause(1.5)
        return ""

    def _tiktok_account_check_result(self, elements) -> str:
        labels = {_words(v) for e in elements for v in (e.text, e.desc) if v and v.strip()}
        if labels & (TT_DRAWER_MARKERS | {"tiktok studio"}):
            return ""
        height = self.screen.size()[1]
        if not any(e.says("Account check") and 0 < e.center[1] < height * 0.30 for e in elements):
            return ""
        return account_health("tiktok", elements)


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
        except (NeedsHuman, SessionCutoff, NonRecoverableStop, RobotError, OutsideWindow, LockHeld, AdbLinkLostError):
            raise
        except Exception as exc:  # the other readers can still provide evidence
            log.info("first-post %s read failed (%s)", name, type(exc).__name__)
            value = None
        evidence[name] = {"value": value, "checked_at": datetime.now(timezone.utc).isoformat()}
    return evidence


def _find_bottom_refresh_tab(elements, labels: tuple[str, ...], id_suffixes: tuple[str, ...], height: int):
    app = filter_app_elements(elements)
    lo_y = height * 0.82
    hi_y = height * 0.96
    for el in app:
        if not el.enabled or not (lo_y <= el.center[1] <= hi_y):
            continue
        if any(el.says(lbl) for lbl in labels) or (id_suffixes and el.resource_id.endswith(id_suffixes)):
            return el
    return None


def _bottom_tab_selected(tab, app_elements) -> bool:
    if tab.selected:
        return True
    x1, y1, x2, y2 = tab.bounds
    return any(
        el.selected and x1 <= el.center[0] <= x2 and y1 <= el.center[1] <= y2
        for el in app_elements
    )


def _feed_surface_fp(worker, platform: str, app_elements, height: int) -> tuple[str, ...]:
    if platform == "youtube":
        creator, caption = worker._extract_shorts_meta(app_elements)
    else:
        creator, caption = worker._extract_meta(app_elements)
    if creator or caption:
        return (norm_handle(creator), " ".join((caption or "").casefold().split()))
    return tuple(
        sorted(
            f"{e.text}|{e.desc}"
            for e in app_elements
            if (e.text or e.desc) and e.center[1] < height * 0.82
        )
    )


def _has_refresh_spinner(elements: list[Element], width: int, height: int) -> bool:
    """Return True when a top-center pull-to-refresh spinner is still loading a refreshed feed."""
    for e in elements:
        if not e.enabled:
            continue
        x1, y1, x2, y2 = e.bounds
        w, h = x2 - x1, y2 - y1
        if w <= 0 or h <= 0 or y1 < 0 or y2 > height * 0.35:
            continue
        rid = (e.resource_id or "").lower()
        if any(tok in rid for tok in ("progress", "spinner", "loading")) and w <= width * 0.35 and h <= height * 0.12:
            return True
        if (
            not e.clickable
            and not e.text
            and not e.desc
            and not rid
            and width * 0.06 <= w <= width * 0.18
            and abs(w - h) <= 14
            and abs(((x1 + x2) / 2.0) - (width / 2.0)) <= width * 0.08
            and height * 0.04 <= y1
            and y2 <= height * 0.28
        ):
            return True
    return False


def refresh_feed_tab(worker, *, wait_s: float = 2.0) -> bool:
    """Return to feed after searches and tap/re-tap the bottom feed tab to refresh recommendations."""
    driver = worker.driver
    screen = worker.screen
    platform = worker.spec.platform
    cfg = REFRESH_BOTTOM_TABS.get(platform)
    if cfg is None:
        return False
    labels, id_suffixes = cfg
    width, height = screen.size()

    app_pkg = str(getattr(worker, "package", "") or getattr(driver, "app_package", "") or "")

    def _in_target_app() -> bool:
        if not app_pkg or isinstance(driver.phone, FakePhone) or not hasattr(driver.phone, "fore_app"):
            return True
        try:
            fore = driver.phone.fore_app()
            pkg = fore[0] if isinstance(fore, (tuple, list)) and len(fore) >= 1 else ""
            usr = fore[1] if isinstance(fore, (tuple, list)) and len(fore) >= 2 else None
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_stop(exc):
                raise
            return False
        if isinstance(driver.phone, AdbPhone):
            return bool(pkg) and pkg == app_pkg and usr == worker.spec.user
        return bool(pkg) and pkg == app_pkg and (usr is None or usr == worker.spec.user)

    def _read_checked() -> list[Element]:
        raw = screen.elements()
        driver.check_environment(raw)
        if getattr(driver, "recovered_focus", False):
            raw = screen.elements()
        return filter_app_elements(raw)

    def _already_on_home_feed(els: list[Element]) -> bool:
        return bool(
            platform == "tiktok"
            and callable(getattr(worker, "_on_foryou", None))
            and worker._on_foryou(els)
        )

    driver.check_environment()
    if platform == "tiktok" and callable(getattr(worker, "_return_to_foryou", None)):
        worker._return_to_foryou()
        app = _read_checked()
        if not _in_target_app():
            driver.check_environment(screen.elements())
            if getattr(driver, "recovered_focus", False):
                app = filter_app_elements(screen.elements())
        tab = _find_bottom_refresh_tab(app, labels, id_suffixes, height) if _in_target_app() else None
        if tab is None and not _already_on_home_feed(app) and _in_target_app():
            worker.poster._back_to_feed()
            app = _read_checked()
            if not _in_target_app():
                driver.check_environment(screen.elements())
                if getattr(driver, "recovered_focus", False):
                    app = filter_app_elements(screen.elements())
            tab = _find_bottom_refresh_tab(app, labels, id_suffixes, height) if _in_target_app() else None
    else:
        worker.poster._back_to_feed()
        app = _read_checked()
        if not _in_target_app():
            driver.check_environment(screen.elements())
            if getattr(driver, "recovered_focus", False):
                app = filter_app_elements(screen.elements())
        tab = _find_bottom_refresh_tab(app, labels, id_suffixes, height) if _in_target_app() else None

    for _ in range(3):
        if tab is not None or not app or _already_on_home_feed(app) or not _in_target_app():
            break
        screen.press_back()
        driver.sleep(1.0)
        if not _in_target_app():
            driver.check_environment(screen.elements())
            if getattr(driver, "recovered_focus", False) and _in_target_app():
                app = filter_app_elements(screen.elements())
                tab = _find_bottom_refresh_tab(app, labels, id_suffixes, height)
                if tab is not None:
                    break
            tab = None
            break
        app = _read_checked()
        tab = _find_bottom_refresh_tab(app, labels, id_suffixes, height)
    if tab is None or not _in_target_app():
        driver.emit({"t": "feed_refresh", "app": platform, "ok": False, "changed": False})
        return False

    already_selected = _bottom_tab_selected(tab, app) or (
        platform == "tiktok" and callable(getattr(worker, "_on_foryou", None)) and worker._on_foryou(app)
    )
    if not already_selected:
        if not driver.safe_tap(tab):
            driver.emit({"t": "feed_refresh", "app": platform, "ok": False, "changed": False})
            return False
        driver.sleep(1.5)
        app = _read_checked()
        tab = _find_bottom_refresh_tab(app, labels, id_suffixes, height) if _in_target_app() else None
        if tab is None:
            driver.emit({"t": "feed_refresh", "app": platform, "ok": False, "changed": False})
            return False

    before_fp = _feed_surface_fp(worker, platform, app, height)
    if not driver.safe_tap(tab):
        driver.emit({"t": "feed_refresh", "app": platform, "ok": False, "changed": False})
        return False
    driver.sleep(wait_s)
    after_app = _read_checked()
    for _ in range(3):
        if not _has_refresh_spinner(after_app, width, height):
            break
        driver.sleep(1.0)
        after_app = _read_checked()

    if platform == "tiktok":
        for_you = next(
            (e for e in after_app if e.enabled and e.says("For You") and 0 < e.center[1] < height * 0.24),
            None,
        )
        if for_you is not None and not for_you.selected:
            if driver.safe_tap(for_you):
                driver.sleep(1.5)
                after_app = _read_checked()

    after_fp = _feed_surface_fp(worker, platform, after_app, height)
    changed = bool(before_fp and after_fp and before_fp != after_fp)
    driver.emit({"t": "feed_refresh", "app": platform, "ok": True, "changed": changed})
    return True
