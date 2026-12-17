"""What a post is, and what came of it (PLAN §8.2, §8.5).

The journal decides the outcome: an error before the press is `failed_before_post` (the post goes back to the
queue), an error after it is `unsure_after_post` (the robot looks for the post and reports its link; the Post
button is never pressed again).
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..errors import AbortPost
from ..upload_watch import UploadStatus, read_upload_notifications

log = logging.getLogger("robotapp")

POSTED = "posted"
UNSURE = "unsure_after_post"
FAILED = "failed_before_post"


class FirstPostExpired(AbortPost):
    """The first-post checks expired before the robot claimed the publish tap."""


class RecoveryBlocked(AbortPost):
    """Recovery flag blocks upload or requires human check before pressing publish."""


class PossiblePublish(AbortPost):
    """A resumed upload, upload notice, or unexpected post-screen exit may have published: never publish twice."""


_DEFAULT_POLL_DELAYS: tuple[float, ...] = (0.08, 0.15, 0.25, 0.4, 0.6, 0.8)

# After "Copy link" the link read polls until the clipboard holds a NEW link, for up to this long. `main` waited a flat
# 1.5 s; the perf stack cut that to 0.15 s and could record the previous post's link (risk 3, 2026-12-12 review).
LINK_COPY_WAIT_S = 2.0
LINK_COPY_POLL_S = 0.2


_TIKTOK_VIDEO_ID = re.compile(r"/video/(\d+)")
_INSTAGRAM_CODE = re.compile(r"/(?:reels?|p|tv)/([A-Za-z0-9_-]+)")
_YOUTUBE_PATH_ID = re.compile(r"/(?:shorts|live|embed)/([A-Za-z0-9_-]+)")
_YOUTUBE_QUERY_ID = re.compile(r"[?&]v=([A-Za-z0-9_-]+)")


_TT_SHORT = re.compile(r"^https?://(?:(?:www|vm|vt)\.)?tiktok\.com/(?:t/)?[A-Za-z0-9]{6,}/?(?:[?#].*)?$", re.I)


def resolve_short_link(url: str, timeout_s: float = 12.0) -> str | None:
    """[NFP] Follow a public TikTok short link (tiktok.com/t/XXXX, vm.tiktok.com/XXXX) to its video URL, or None.

    TikTok gives a NEW short code every time "Copy link" is tapped, so two reads of one video never share a key.
    The short link redirects (public, no login) to `/@user/video/<id>`: that id identifies the post.
    """
    import urllib.request

    req = urllib.request.Request(url.strip(), headers={"User-Agent": "Mozilla/5.0 (Linux; Android 13)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310 - a public link, no credentials
            return resp.geturl()
    except Exception:  # noqa: BLE001 - offline / blocked: the caller treats "unknown" as unknown, never as equal
        return None


def link_author_ok(link: str | None, handle: str | None) -> bool | None:
    """[NFP] Is `link` a video of `handle`? True / False, or None when it cannot be proven (offline, no handle).

    TikTok only: the short link is followed to `/@author/video/<id>`. A link of ANOTHER author is a stray video from
    the For You feed (the 2026-12-13 bench read `@cortis_bighit`'s video as the account's newest post).
    """
    h = (handle or "").strip().lstrip("@").lower()
    if not link or not h or not link.strip().lower().startswith(("http://", "https://")):
        return None
    low = link.strip()
    m = re.search(r"tiktok\.com/@([^/?#]+)/video/", low, re.I)
    if m is None and _TT_SHORT.match(low):
        final = resolve_short_link(low)
        m = re.search(r"tiktok\.com/@([^/?#]+)/video/", final or "", re.I)
    if m is None:
        return None
    return m.group(1).lower() == h


def link_identity(link: str | None) -> str | None:
    """`link_key`, except a TikTok short link is followed to its video id so two copies of one post compare equal."""
    key = link_key(link)
    if link and _TT_SHORT.match(link.strip()):
        final = resolve_short_link(link)
        if final:
            resolved = link_key(final)
            if resolved and resolved.startswith("tiktok:") and "/" not in resolved[7:]:
                return resolved
    return key


def link_key(link: str | None) -> str | None:
    """What identifies a post in a link: the same post gives the same key, whatever the URL's decoration.

    TikTok: the numeric video id. Instagram: the shortcode (case-sensitive). YouTube: the video id. Any other link:
    host and path without the scheme, `www.`, query and fragment. Used to compare the link just read with the
    clipboard's old link and with the links of earlier posts.
    """
    text = (link or "").strip()
    if not text:
        return None
    m = re.match(r"^[a-z][a-z0-9+.-]*://([^/?#]+)([^?#]*)(.*)$", text, re.I)
    if not m:
        return text
    host = m.group(1).lower()
    path = m.group(2)
    rest = m.group(3)
    if host.endswith("tiktok.com"):
        v = _TIKTOK_VIDEO_ID.search(path)
        return f"tiktok:{v.group(1)}" if v else f"tiktok:{path.strip('/')}"
    if host.endswith("instagram.com"):
        v = _INSTAGRAM_CODE.search(path)
        return f"instagram:{v.group(1)}" if v else f"instagram:{path.strip('/')}"
    if host == "youtu.be" or host.endswith(".youtu.be"):
        return f"youtube:{path.strip('/').split('/')[0]}"
    if host.endswith("youtube.com"):
        v = _YOUTUBE_PATH_ID.search(path) or _YOUTUBE_QUERY_ID.search(rest)
        if v:
            return f"youtube:{v.group(1)}"
    return host.removeprefix("www.") + path.rstrip("/")


def safe_elements(screen, reconnect=None):
    """Read `screen.elements()`, calling `reconnect()` once if a transient u2 disconnect occurs."""
    try:
        return list(screen.elements())
    except Exception as exc:  # noqa: BLE001 - transient uiautomator2 server drop
        from ..adb import _is_fatal_adb_guard

        if _is_fatal_adb_guard(exc):
            raise
        if callable(reconnect):
            fresh = reconnect()
            if fresh is not None:
                screen = fresh
            return list(screen.elements())
        raise


def poll_adaptive(
    predicate,
    *,
    timeout_s: float,
    clock=None,
    sleep=None,
    delays: tuple[float, ...] = _DEFAULT_POLL_DELAYS,
):
    """Poll `predicate()` with fast adaptive backoff until truthy or `timeout_s` expires."""
    clk = clock or time.monotonic
    slp = sleep or time.sleep
    deadline = clk() + max(0.0, float(timeout_s))
    step_idx = 0
    while True:
        val = predicate()
        if val:
            return val
        now = clk()
        if now >= deadline:
            return val
        delay = delays[min(step_idx, len(delays) - 1)]
        step_idx += 1
        slp(min(delay, deadline - now))


def elements_key(elements) -> tuple[str, ...]:
    """Canonical set of visible app text/desc labels for change detection (ignores live SystemUI ticks)."""
    return tuple(
        sorted(
            {
                (e.text or e.desc or "").strip().lower()
                for e in (elements or ())
                if (e.text or e.desc) and not (getattr(e, "resource_id", "") or "").startswith("com.android.systemui:")
            }
        )
    )


def poll_elements(
    screen,
    check,
    *,
    timeout_s: float,
    reconnect=None,
    filter_fn=None,
    fallback_last: bool = False,
    delays: tuple[float, ...] = _DEFAULT_POLL_DELAYS,
):
    """Poll UI elements adaptively until `check(els)` is truthy, optionally returning the last read."""
    last: list = []

    def _probe():
        els = safe_elements(screen, reconnect)
        if filter_fn is not None:
            els = [e for e in els if filter_fn(e)]
        last[:] = els
        return check(els)

    val = poll_adaptive(_probe, timeout_s=timeout_s, delays=delays)
    return val if val else (list(last) if fallback_last else val)


def poll_screen_change(
    screen,
    before_elements,
    *,
    match_fn=None,
    timeout_s: float = 3.5,
    reconnect=None,
    delays: tuple[float, ...] = _DEFAULT_POLL_DELAYS,
):
    """Poll adaptively until `match_fn(cur)` holds or the screen's visible labels change."""
    before_key = elements_key(before_elements)
    return poll_elements(
        screen,
        lambda cur: cur if ((match_fn is not None and match_fn(cur)) or elements_key(cur) != before_key) else None,
        timeout_s=timeout_s,
        reconnect=reconnect,
        delays=delays,
    )


def _platform_of(poster) -> str:
    name = type(poster).__name__.lower()
    return "youtube" if "youtube" in name else "instagram" if "instagram" in name else "tiktok"


class PosterFlowMixin:
    """Shared screen-reconnect and StepRunner snapshot-handoff helpers for platform posters."""

    def _reconnect_screen(self):
        """Stage 2d: a dead uiautomator2 attach is replaced by a fresh one (the sitting supplies it)."""
        reconnect = getattr(self, "reconnect_screen", None)
        if reconnect is None:
            return None
        fresh = reconnect()
        if fresh is not None:
            self.screen = fresh
        return self.screen

    def _safe_elements(self):
        return safe_elements(self.screen, self._reconnect_screen)

    def _note_seen(self, elements) -> None:
        """Share a verified fresh UI snapshot with the active StepRunner and the next step."""
        self._cached_elements = list(elements) if elements is not None else None
        runner = getattr(self, "_active_runner", None)
        if runner is not None:
            runner.note_seen(elements)

    def _take_cached_elements(self):
        els = getattr(self, "_cached_elements", None)
        self._cached_elements = None
        runner = getattr(self, "_active_runner", None)
        if els is None and runner is not None:
            els = runner.take_before_seen()
        return els

    def _fresh_elements(self):
        """A brand-new `screen.elements()` read, never a cached or StepRunner snapshot.

        The press (Post / Share / Upload) and `_guard_no_prior_publish` must look at the screen as it is now. A
        cached snapshot can be seconds old, and the guard exists to catch an upload or a published post that such
        a snapshot does not show (the 2026-12-08 double publish).
        """
        self._cached_elements = None
        runner = getattr(self, "_active_runner", None)
        if runner is not None:
            runner.take_before_seen()   # drop the hand-off snapshot so no later step reuses it either
        return self._safe_elements()

    # --- reading the link after "Copy link" (risk 3): never record a stale link ---------------------------------

    def _link_baseline(self, extract) -> str | None:
        """The link on the clipboard right before "Copy link", or None. Best effort; call it BEFORE the tap."""
        if getattr(self, "_probe_mode", False):
            return None  # [NFP] a probe re-reads the newest post on purpose: the clipboard may hold that very link
        try:
            value = self.screen.clipboard()
        except Exception:  # noqa: BLE001 - an unreadable clipboard means there is no old link to compare with
            return None
        if not value:
            return None
        try:
            return extract(value)
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _wall_epoch() -> float:
        """Unix time now. Not `time.time`: tests swap the module clock of a poster for a fake without `time()`."""
        from datetime import datetime, timezone

        return datetime.now(timezone.utc).timestamp()

    def _vpn_gate(self) -> None:
        """[NFP] The last check before a press: the space's VPN must be up (healed now if not).

        2026-12-13 Speed Instagram: the VPN died, four rebuilds failed, and Share had already been pressed: the
        upload never left the phone and the post ended UNSURE. A VPN that is down BEFORE the press costs nothing
        (nothing is pressed yet, the sitting rebuilds it or stops with `failed_before_post`). The app is brought
        back to the front afterwards. Raises when the VPN cannot be brought up.
        """
        ensure = getattr(self, "ensure_vpn", None)
        if ensure is None or not getattr(self, "user", 0):
            return
        ok = True
        try:
            ok = ensure()
        finally:
            # Only SFA (the VPN app, opened by a rebuild) is sent away from. Anything else in front (the Play "download
            # additional files" sheet over the TikTok editor) is the step's own pop-up to answer: relaunching the app
            # over it threw the editor away and left the feed (2026-12-13 17:25, two sittings in a row).
            try:
                package = (self.phone.fore_app() or ("", ""))[0]
            except Exception:  # noqa: BLE001 - a phone that cannot say: leave the screen alone
                package = ""
            if package == "io.nekohasekai.sfa":
                try:
                    bring_app_to_front(self.phone, self.package, self.user)
                except Exception:  # noqa: BLE001 - the step proof that follows notices a lost app
                    pass
        if ok is False:
            raise RuntimeError("the space's VPN is down and could not be rebuilt: not pressing (nothing was pressed)")

    def probe_link(self, expected: str | None = None) -> dict:
        """[NFP] Read the link of the newest post on the profile WITHOUT posting anything (a dry-run bench step).

        It runs the poster's real link-read path (profile -> newest video -> share/copy link), so a dry run can
        measure the step that failed most in the journal. The app is restarted first (the dry run left it on an
        unsent draft; nothing is pressed). `expected` is the newest link the journal holds for this account; a
        link that does not match it is reported as `match: false`, never silently accepted.
        """
        began = time.monotonic()
        out: dict = {"ok": False, "url": None, "match": None, "s": 0.0, "error": None}
        self._probe_mode = True
        try:
            try:
                self.phone.force_stop(self.package, self.user)
            except Exception:  # noqa: BLE001
                pass
            self._open()
            url = self._read_link()
            out["url"] = url
            out["ok"] = bool(url) and url_matches_platform(getattr(self, "platform", None) or _platform_of(self), url)
            if not url:
                out["error"] = "the link read returned nothing (no exception)"
            if expected and url:
                same = link_key(url) == link_key(expected)
                out["match"] = same or link_identity(url) == link_identity(expected)
        except Exception as exc:  # noqa: BLE001 - a probe never raises: the bench records why it failed
            out["error"] = f"{type(exc).__name__}: {exc}"[:300]
        finally:
            self._probe_mode = False
            out["s"] = round(time.monotonic() - began, 1)
            if not out["ok"]:
                try:
                    self._shot("nfp-probe-fail")
                    texts = [(e.text or e.desc) for e in self.screen.elements() if (e.text or e.desc)][:30]
                    out["screen"] = texts
                except Exception:  # noqa: BLE001
                    pass
        return out

    def _begin_link_scope(self, spec) -> None:
        """Call at the start of `post()`: say which post is being read, so the journal check skips its own link."""
        self._link_scope = (spec.platform, spec.upload_id)
        self._link_handle = (getattr(spec, "expect_handle", "") or "").strip().lstrip("@").lower()
        self._journal_link_keys_cache = None

    def _journal_link_keys(self) -> set[str]:
        """Link keys of the posts the journal already holds as `posted` on this platform (other uploads only).

        This is the memory that survives a restart and a secondary space: in a space (Users 10/11/12) u2 reads
        the owner's clipboard, so a missed "Copy link" tap leaves yesterday's link for Chrome to paste. Read once
        per post; an unreadable journal leaves the other checks in force (the press guard does not use this).
        """
        cached = getattr(self, "_journal_link_keys_cache", None)
        if cached is not None:
            return cached
        keys: set[str] = set()
        scope = getattr(self, "_link_scope", None)
        reader = getattr(getattr(self, "journal", None), "posted_urls", None)
        if scope and callable(reader):
            platform, upload_id = scope
            try:
                keys = {k for k in (link_key(u) for u in reader(platform, exclude_upload_id=upload_id)) if k}
            except Exception as exc:  # noqa: BLE001 - best effort: the in-memory and pre-copy checks still apply
                log.warning("%s: could not read the posted links from the journal: %s", type(self).__name__, exc)
        self._journal_link_keys_cache = keys
        return keys

    def _link_is_fresh(self, link: str | None, old_link: str | None) -> bool:
        """True when `link` is not the clipboard's pre-copy link, nor a link of an earlier post.

        "Earlier post" means one recorded in this sitting (memory) or one the journal holds as `posted` for another
        upload of this platform. Links are compared by their key (the video id), not as raw text.
        """
        if not link:
            return False
        if link.strip().lower().startswith(("http://", "https://")) and not is_post_link(_platform_of(self), link):
            log.warning("%s: the link read (%s) is not the link of a post (a profile or home page?); not recording it",
                        type(self).__name__, link.strip())
            return False
        if getattr(self, "_probe_mode", False):
            return True  # [NFP] the probe reads an OLD post's link on purpose; the caller checks it against the journal
        key = link_key(link)
        who = type(self).__name__
        if old_link and key == link_key(old_link):
            log.warning("%s: the link read (%s) is the one on the clipboard before 'Copy link'; not recording it",
                        who, link.strip())
            return False
        if key in self._recorded_links():
            log.warning("%s: the link read (%s) was already recorded for an earlier post of this job; not recording it",
                        who, link.strip())
            return False
        if key in self._journal_link_keys():
            log.warning("%s: the link read (%s) is already in the journal as another post's link; not recording it",
                        who, link.strip())
            return False
        return True

    def _recorded_links(self) -> set[str]:
        """Link keys recorded so far for this job. Kept on the sitting's journal object: one per sitting, so it
        lasts across the posts of a sitting and never leaks into another sitting."""
        holder = getattr(self, "journal", None)
        if holder is None:
            holder = self
        store = getattr(holder, "_robotapp_recorded_links", None)
        if not isinstance(store, dict):
            store = {}
            try:
                setattr(holder, "_robotapp_recorded_links", store)
            except Exception:  # noqa: BLE001 - no place to keep it: the pre-copy comparison still applies
                return set()
        return store.setdefault(str(getattr(self, "job_id", "")), set())

    def _remember_link(self, link: str) -> str:
        key = link_key(link)
        if key:
            self._recorded_links().add(key)
        return link

    def _accept_link(self, link: str | None, old_link: str | None) -> str | None:
        """`link` when it is fresh (and then remembered), else None."""
        if self._link_is_fresh(link, old_link):
            return self._remember_link(link)  # type: ignore[arg-type]
        return None

    def _poll_fresh_clipboard(
        self,
        extract,
        old_link: str | None,
        *,
        timeout_s: float | None = None,
        interval_s: float = LINK_COPY_POLL_S,
    ) -> tuple[str | None, bool]:
        """Read the clipboard until it holds a NEW link. Returns `(link, stale_seen)`.

        `stale_seen` is True when the clipboard only ever showed an old link (the copy did not land). In a
        secondary space u2 reads the owner's clipboard, not the space's: one read only, the callers' other
        readers (paste in Chrome / search box) take over.
        """
        if timeout_s is None:
            timeout_s = 0.0 if getattr(self, "user", 0) else LINK_COPY_WAIT_S
        deadline = time.monotonic() + timeout_s
        stale_seen = False
        while True:
            try:
                value = self.screen.clipboard()
            except Exception:  # noqa: BLE001
                value = None
            link = extract(value) if value else None
            if link:
                if self._link_is_fresh(link, old_link):
                    return self._remember_link(link), False
                stale_seen = True
            if time.monotonic() >= deadline:
                return None, stale_seen
            time.sleep(interval_s)


def detect_resumed_upload(
    phone,
    package: str,
    user: int,
    baseline: UploadStatus | None = None,
    *,
    active_banner: bool = False,
    done_banner: bool = False,
    platform_label: str = "upload",
) -> tuple[bool, bool, str]:
    """Check Android upload notifications + on-screen banners for an already-in-flight or resumed upload.

    Returns ``(is_active, is_done, reason)``. Ignores a stale ``done`` notification that was already
    present with the exact same detail before the poster opened the app.
    """
    try:
        st = read_upload_notifications(phone, package, user)
    except Exception:  # noqa: BLE001 - synthetic test phones without shell support
        st = UploadStatus()
    if st.active:
        return True, False, f"active {platform_label} upload notification ({st.detail or 'uploading'})"
    if st.done:
        is_stale_same = baseline is not None and baseline.done and baseline.detail == st.detail
        if not is_stale_same:
            return False, True, f"{platform_label} upload-complete notification ({st.detail or 'done'})"
    if active_banner:
        return True, False, f"active {platform_label} upload banner on screen"
    if done_banner:
        return False, True, f"{platform_label} upload-complete banner on screen"
    return False, False, ""


def detach_screen(screen) -> None:
    """Detach uiautomator2 before cold-starting a social app so AccessibilityManager.isEnabled() starts false."""
    detach = getattr(screen, "detach", None)
    if callable(detach):
        try:
            detach()
        except Exception:  # noqa: BLE001 - best effort; never block app launch
            pass


def ensure_input_driver_started(screen) -> bool:
    """Start `screen.input_driver` before app launch so `/dev/uinput` is never hot-plugged mid-session."""
    driver = getattr(screen, "input_driver", None)
    starter = getattr(driver, "start", None)
    if not callable(starter):
        return False
    try:
        starter()
        return True
    except Exception:  # noqa: BLE001 - graceful fallback so morning runs never stall
        return False


_KEYBOARD_LABELS = ("clear text", "switch ime", "adb keyboard")


def keyboard_visible(phone, elements) -> bool:
    """True while an IME is up: its own bar's labels, or Android's `mInputShown=true` state."""
    if any((getattr(e, "text", "") or "").strip().lower() in _KEYBOARD_LABELS for e in (elements or ())):
        return True
    if phone is None:
        return False
    try:
        out = phone.shell("dumpsys input_method | grep -m1 mInputShown", timeout=10)
    except Exception:  # noqa: BLE001 - a phone that cannot answer is not proof of a keyboard
        return False
    return "mInputShown=true" in (out or "")


def dismiss_keyboard_safely(
    screen,
    phone,
    *,
    stay_on_sig=None,
    sleep=time.sleep,
    out_elements: list | None = None,
) -> bool:
    """Hide the soft keyboard, falling back to Back ONLY while the keyboard is confirmed visible.

    Returns True if the keyboard is confirmed gone (or never up), False if pressing Back caused us
    to leave ``stay_on_sig``. When ``out_elements`` is supplied, it is populated with the last
    verified screen elements so callers avoid an immediate duplicate UI dump.
    """
    try:
        screen.hide_keyboard()
    except Exception:  # noqa: BLE001
        pass
    sleep(0.15)
    for _ in range(2):
        els = screen.elements()
        if not keyboard_visible(phone, els):
            if out_elements is not None:
                out_elements[:] = els
            return True
        screen.press_back()
        sleep(0.25)
        after = screen.elements()
        if stay_on_sig is not None and not stay_on_sig.matches(after):
            if out_elements is not None:
                out_elements[:] = after
            return False
    final = screen.elements()
    if out_elements is not None:
        out_elements[:] = final
    return not keyboard_visible(phone, final)


def tap_xy(screen, phone, x: int, y: int) -> None:
    """Route coordinate taps through `screen.tap_xy` (InputDriver when on) instead of raw `adb shell input tap`."""
    fn = getattr(screen, "tap_xy", None)
    if callable(fn):
        fn(x, y)
    else:
        phone.tap(x, y)


def bring_app_to_front(phone, package: str | None, user: int) -> None:
    """Resume ``package`` in front only when another window (for example SFA) stole focus."""
    if phone is None or not package:
        return
    try:
        focus = phone.focused_window() or ""
    except Exception:  # noqa: BLE001
        focus = ""
    if package not in focus:
        phone.start_app(package, user)


_SECURE_KEYGUARD_MARKERS = (
    "keyguard_pin",
    "keyguard_password",
    "keyguard_pattern",
    "bouncer",
    "passwordentry",
    "pinentry",
)
_LOCKSCREEN_RIDS = (
    "com.android.systemui:id/faceunlock_view",
    "com.android.systemui:id/keyguard_",
    "com.android.systemui:id/lock_icon",
)
_SHADE_RIDS = (
    "com.android.systemui:id/notification_panel",
    "com.android.systemui:id/notification_stack_scroller",
    "com.android.systemui:id/quick_settings_panel",
    "com.android.systemui:id/scrim_behind",
)


def dismiss_system_shade_or_keyguard(
    phone,
    elements=None,
    *,
    user: int = 0,
    package: str = "",
) -> bool:
    """Collapse an unlocked SystemUI notification shade or wake a non-PIN secondary-space keyguard.

    Returns True when a recovery action was taken. Raises NonRecoverableStop on secure PIN/bouncer
    or locked User 0 keyguard. Re-raises all fatal ADB/window/lock stops.
    """
    from ..adb import _is_fatal_adb_guard
    from ..errors import NeedsHuman, NonRecoverableStop
    from ..spaces import _kg_state, _read_keyguard_state, wake_screen_stealth

    has_shade_el = False
    has_kg_el = False
    if elements is not None:
        all_rids = [(getattr(e, "resource_id", "") or "").lower() for e in elements if getattr(e, "resource_id", "")]
        if any(m in rid for rid in all_rids for m in _SECURE_KEYGUARD_MARKERS):
            raise NonRecoverableStop(
                "screen locked with PIN/pattern/bouncer",
                scope="phone",
                kind="needs_human",
            )
        has_own_app = bool(package) and any(rid.startswith(f"{package.lower()}:") for rid in all_rids)
        if not has_own_app:
            has_kg_el = any(rid.startswith(_LOCKSCREEN_RIDS) for rid in all_rids)
            has_shade_el = any(rid in _SHADE_RIDS for rid in all_rids)
            if not has_shade_el and any(rid.startswith("com.android.systemui:") for rid in all_rids):
                labels = " ".join(
                    f"{getattr(e, 'text', '')} {getattr(e, 'desc', '')}".lower()
                    for e in elements
                )
                if any(
                    tok in labels
                    for tok in ("wireless debugging", "tap to turn off", "clear all", "manage notifications")
                ):
                    has_shade_el = True
        if not has_shade_el and not has_kg_el:
            return False

    try:
        focus, policy = _read_keyguard_state(phone, timeout=5.0)
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_adb_guard(exc) or isinstance(exc, (NonRecoverableStop, NeedsHuman)):
            raise
        focus, policy = "", ""

    focus_low = (focus or "").lower()
    if any(tok in focus_low for tok in ("bouncer", "keyguardpin", "keyguardpassword", "keyguardpattern")):
        raise NonRecoverableStop(
            "screen locked with PIN/pattern/bouncer",
            scope="phone",
            kind="needs_human",
        )
    needs_action, is_locked = _kg_state(focus, policy)
    if not needs_action and not has_shade_el and not has_kg_el:
        return False

    if is_locked or (has_kg_el and not has_shade_el and not needs_action):
        if user == 0:
            raise NonRecoverableStop(
                "refusing automatic lockscreen unlock on User 0",
                scope="phone",
                kind="needs_human",
            )
        log.info("dismiss_system_shade_or_keyguard: waking secondary space %d keyguard", user)
        try:
            wake_screen_stealth(phone, user_id=user, deadline=time.monotonic() + 12.0)
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_adb_guard(exc) or isinstance(exc, (NonRecoverableStop, NeedsHuman)):
                raise
            log.warning("could not dismiss keyguard on user %d: %s", user, exc)
            return False
        return True

    log.info("dismiss_system_shade_or_keyguard: collapsing notification shade over %s", package or "app")
    try:
        phone.shell("cmd statusbar collapse", timeout=5)
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_adb_guard(exc) or isinstance(exc, (NonRecoverableStop, NeedsHuman)):
            raise
        log.warning("could not collapse statusbar: %s", exc)
        return False
    return True


def wake_if_asleep(phone, *, user: int = 0) -> bool:
    """[NFP] Wake the display when off and collapse any covering notification shade/keyguard before opening an app.

    2026-12-13 bench: with the screen off the dump shows only lock-screen notifications and the poster waited
    90 s for a home screen that could not appear. 2026-12-17 dry run: an unlocked Notification Shade over an
    awake screen caused the same 90 s stall on TikTok `_open()`.
    """
    from ..adb import _is_fatal_adb_guard
    from ..errors import NeedsHuman, NonRecoverableStop

    try:
        out = (phone.shell("dumpsys power | grep -E 'mWakefulness=|Display Power: state='", timeout=10) or "").lower()
    except Exception as exc:  # noqa: BLE001
        if _is_fatal_adb_guard(exc) or isinstance(exc, (NonRecoverableStop, NeedsHuman)):
            raise
        return False
    if any(m in out for m in ("wakefulness=asleep", "wakefulness=dozing", "state=off", "state=doze")):
        log.info("the screen was off before opening the app: waking it")
        try:
            from ..spaces import wake_screen_stealth

            wake_screen_stealth(phone, user_id=user, deadline=time.monotonic() + 12.0)
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_adb_guard(exc) or isinstance(exc, (NonRecoverableStop, NeedsHuman)):
                raise
            log.warning("could not wake the screen: %s", exc)
            return False
        return True
    return dismiss_system_shade_or_keyguard(phone, None, user=user)


def heal_vpn_interval(
    phone,
    package: str | None,
    user: int,
    ensure_vpn,
    last_heal_s: float,
    interval_s: float = 30.0,
) -> float:
    """Check and heal the space VPN once per ``interval_s`` during long waits, then restore the app."""
    now = time.monotonic()
    if ensure_vpn is None or now - last_heal_s < interval_s:
        return last_heal_s
    try:
        ensure_vpn()
    finally:
        try:
            bring_app_to_front(phone, package, user)
        except Exception:  # noqa: BLE001 - best effort; never abort post/wait on resume error
            pass
    return time.monotonic()


_last_front_trace = 0.0


def trace_foreign_front(phone, package: str | None, wanted: str | None, where: str = "") -> None:
    """Log WHO put another app in front of the poster (read-only; at most once a minute).

    2026-12-12 07:35: a Chrome tab (m.facebook.com) opened over G2G TikTok and nobody knows what launched it.
    The next time, the log says which activity is on top, which app launched it and the link it was given.
    """
    global _last_front_trace
    now = time.monotonic()
    if now - _last_front_trace < 60.0:
        return
    _last_front_trace = now
    try:
        out = phone.shell(
            "dumpsys activity activities | grep -E 'mResumedActivity|mFocusedApp|launchedFromPackage|"
            "dat=|cmp=|callingPackage' | head -n 14",
            timeout=20,
        )
    except Exception as exc:  # noqa: BLE001 - a trace must never break the post
        log.warning("foreign app in front (%s over %s) %s: could not read who launched it: %s",
                    package, wanted, where, exc)
        return
    log.warning("foreign app in front (%s over %s) %s: %s", package, wanted, where,
                " | ".join(line.strip() for line in (out or "").splitlines() if line.strip())[:900])


def split_caption(caption: str) -> tuple[str, list[str]]:
    """ClipMaker's own split (phone_posts.split_tags): the text, then the hashtags typed one by one."""
    tags = re.findall(r"#\w+", caption or "")
    return re.sub(r"[ \t]*#\w+", "", caption or "").strip(), tags


_POST_LINK = {
    # [NFP] a post's OWN link, not any page of the platform (the bench saw an Instagram PROFILE link accepted)
    "instagram": re.compile(r"^https?://(?:[a-z0-9-]+\.)?instagram\.com/(?:[^/?#]+/)?(?:reel|reels|p|tv)/[A-Za-z0-9_-]{2,}", re.I),
    "youtube": re.compile(
        r"^https?://(?:[a-z0-9-]+\.)?(?:youtube\.com/(?:shorts/[A-Za-z0-9_-]{3,}|watch\?(?:[^#]*&)?v=[A-Za-z0-9_-]{3,})"
        r"|youtu\.be/[A-Za-z0-9_-]{3,})", re.I),
    "tiktok": re.compile(
        r"^https?://(?:[a-z0-9-]+\.)?tiktok\.com/(?:@[^/?#]+/video/\d+|t/[A-Za-z0-9]+|v/\d+"
        r"|(?!(?:explore|foryou|following|live|search|upload|messages|discover|tag|music|login|signup)(?:[/?#]|$))"
        r"[A-Za-z0-9]+/?(?:[?#].*)?$)", re.I),
}


def is_post_link(platform: str, url: str | None) -> bool:
    """True when `url` is the link of ONE post of `platform` (a reel/shorts/video link), not a profile or home page."""
    rx = _POST_LINK.get(platform)
    return bool(url and rx and rx.match(url.strip()))


def url_matches_platform(platform: str, url: str | None) -> bool:
    """True when `url` is a post link of `platform` (or not an http(s) URL in synthetic stubs / empty)."""
    if not url:
        return True
    low = url.strip().lower()
    if not (low.startswith("http://") or low.startswith("https://")):
        return True
    if platform in _POST_LINK:
        return is_post_link(platform, url)
    return True


@dataclass
class PostSpec:
    upload_id: str
    platform: str
    video: Path
    length_s: float | None = None
    caption: str = ""
    hashtags: list[str] = field(default_factory=list)
    title: str = ""  # YouTube
    sound: str | None = None  # "trending" | None
    sound_required: bool = False
    pinned_comment: str = ""  # YouTube
    media_uri: str | None = None  # content:// of the pushed clip, for a share intent
    expect_handle: str = ""  # the account the row belongs to; a different signed-in handle stops before Post
    profile_id: str = ""  # Chameleon profile UUID for mid-run session recovery (auto_login)
    first_post_valid_until: datetime | None = None

    def check_first_post(self, now: datetime | None = None) -> None:
        if self.first_post_valid_until is not None and (now or datetime.now(timezone.utc)) >= self.first_post_valid_until:
            raise FirstPostExpired("the first-post check deadline has passed")

    def check_recovery_flag(self, now: datetime | None = None, path: Path | None = None) -> None:
        from ..recovery_flags import upload_block_reason

        why = upload_block_reason(self.profile_id, now=now, path=path)
        if why:
            raise RecoveryBlocked(why)

    @property
    def full_caption(self) -> str:
        tags = " ".join(t for t in self.hashtags if t)
        return " ".join(part for part in (self.caption.strip(), tags) if part)


@dataclass
class PostResult:
    upload_id: str
    platform: str
    outcome: str
    url: str | None = None
    handle: str | None = None
    reason: str | None = None
    engaged_s: float = 0.0
    sound: str | None = None

    @property
    def ok(self) -> bool:
        return self.outcome == POSTED

    def as_event(self) -> dict[str, object]:
        body: dict[str, object] = {
            "t": "done",
            "post": self.upload_id,
            "platform": self.platform,
            "outcome": self.outcome,
            "engaged_s": round(self.engaged_s, 1),
            "sound": self.sound,
        }
        if self.url:
            body["url"] = self.url
        if self.handle:
            body["handle"] = self.handle
        if self.reason:
            body["reason"] = self.reason
        return body
