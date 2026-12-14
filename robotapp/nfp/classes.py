"""[NFP] The failure classes of the journal (2026-11-18 to 2026-12-13).

One class = one root cause. `classify()` maps a journal row to a class by platform, event and reason text.
The replay suite (`robotapp/nfp/replay.py`) holds one fake-phone test per class; the catalogue
(`tools/nfp_catalogue.py`) groups the journal by the same classes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

FAILED = "failed_before_post"
UNSURE = "unsure_after_post"


@dataclass(frozen=True)
class FailureClass:
    id: str
    event: str  # FAILED | UNSURE
    platforms: tuple[str, ...]  # ("youtube", "instagram", "tiktok")
    pattern: str  # regex on the journal reason (case-insensitive)
    root: str
    fix: str
    status: str  # fixed-proven | fixed-unproven | guarded | environment | open
    tests: tuple[str, ...] = field(default=())  # pytest node ids (relative to repo root)

    def matches(self, platform: str, event: str, reason: str) -> bool:
        return (
            event == self.event
            and (platform or "") in self.platforms
            and re.search(self.pattern, reason or "", re.I | re.S) is not None
        )


YT, IG, TT = "youtube", "instagram", "tiktok"
ALL = (YT, IG, TT)

_CLASS_LIST: list[FailureClass] = []


def _c(*a, **k) -> FailureClass:
    c = FailureClass(*a, **k)
    _CLASS_LIST.append(c)
    return c


# --- unsure_after_post: the press happened, something after it was not proven -----------------------------------
_c("yt_link_share_sheet", UNSURE, (YT,), r"link not readable|share sheet|video's menu|View channel|You page",
   "The link read acted on a page it had not proven (menu still open or gone; Share tap lost on the sliding sheet; "
   "retry assumed the You page).", "`_open_share_sheet` re-reads, 3 tries; `_reach_channel_page` proves the page first (f2a78d2).",
   "fixed-unproven")
_c("ig_link_menu", UNSURE, (IG,), r"link not readable|Reel's menu|is not on screen",
   "The profile grid / Reel menu was not proven before the tap, or the Reel was still processing.",
   "Link read through the Reel's own menu with page proofs.", "fixed-unproven")
_c("tt_link_profile", UNSURE, (TT,), r"link not readable|newest video|Share button is not on the video",
   "The profile page or the newest video was not on screen when the read began.",
   "`_open_profile` calls `_back_to_feed` first.", "fixed-unproven")
_c("ig_share_unconfirmed", UNSURE, (IG,), r"share did not finish|could not confirm the Share tap|share pressed",
   "Share pressed; the upload never left the phone (VPN died / editor draft dialog) or the tap was not confirmed.",
   "The wait never presses Back on the editor; `Keep editing` on the discard dialog.", "fixed-unproven")
_c("tt_post_unconfirmed", UNSURE, (TT,), r"upload overlay|hard cap|Post tap|press published nothing|post pressed",
   "Post pressed; the upload overlay did not finish within the cap, or the press published nothing.",
   "Upload watch + profile check before UNSURE.", "guarded")
_c("yt_upload_unconfirmed", UNSURE, (YT,), r"upload pressed|hard cap|Upload tap|upload wait",
   "Upload pressed; the upload wait hit its cap or the tap was not confirmed.", "Upload watch.", "guarded")

# --- failed_before_post: nothing was pressed ---------------------------------------------------------------------
_c("signed_out", FAILED, ALL, r"not signed in|no account name|no account avatar|logged out|signed-in handle",
   "The app showed a signed-out or unreadable account page.", "Stops the post (needs human).", "environment")
_c("home_not_reached", FAILED, ALL, r"did not reach its home screen",
   "The app did not reach the feed in the time limit (cold start, popup, VPN).", "Popup table + restart-from-open.",
   "fixed-unproven")
_c("g2g_check", FAILED, (YT, TT), r"gNg check failed|g2g check failed|\dg\d check failed",
   "The G2G brand check refused the sitting.", "Guard (by design).", "guarded")
_c("vpn_slow", FAILED, ALL, r"VPN upload speed|vpn_slow",
   "The space's VPN upload probe read under 60 KB/s (or got no answer) once after one rebuild; the brand was skipped on noise (2026-12-13 17:10, proxy fine at 400 KB/s).",
   "Two more spaced probes after the rebuild; the floor itself is unchanged.", "fixed-unproven")
_c("transport_offline", FAILED, ALL, r"device offline|not found|transport",
   "adb dropped.", "Relink rounds.", "environment")
_c("tt_gallery_length", FAILED, (TT,), r"gallery shows",
   "The gallery tile length did not match the clip.", "Length assert before Next.", "guarded")
_c("ig_caption_field", FAILED, (IG,), r"caption field is not on the share screen|caption did not stick",
   "The share screen was not up when the caption was typed.", "Step proof.", "fixed-unproven")
_c("ig_create_missing", FAILED, (IG,), r"no create button|create \(\+\)|create sheet|create action opened|REEL tab",
   "The create entry was not on the home page.", "Home proof + restart.", "fixed-unproven")
_c("ig_pre_post_other", FAILED, (IG,), r"never reached|step '",
   "A pre-post step did not reach its screen.", "StepRunner.", "fixed-unproven")
_c("yt_screen_wait", FAILED, (YT,), r"waited \d+s for|details screen|bottom bar|UiObjectNotFound|create \(\+\)|tab is not",
   "A YouTube screen did not appear in the time (drafts, trim, picker, gallery, popups).",
   "Draft picker, trim and popup handlers.", "fixed-unproven")
_c("tt_screen_wait", FAILED, (TT,), r"waited \d+s for|is not on screen|button is not on screen",
   "A TikTok screen did not appear in the time.", "Screen signatures.", "fixed-unproven")

_OTHER = {YT: "other_youtube", IG: "other_instagram", TT: "other_tiktok"}
CLASSES: dict[str, FailureClass] = {c.id: c for c in _CLASS_LIST}


def classify(platform: str, event: str, reason: str) -> str:
    for c in _CLASS_LIST:
        if c.matches(platform, event, reason):
            return c.id
    return f"{_OTHER.get(platform or '', 'other')}_{'failed' if event == FAILED else 'unsure'}"
