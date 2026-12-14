"""Where the posting browse starts, and the switches for the new browse (warmup fix S5, 2026-12-13).

The upload sandwich (browse before and after each post) used to start on the app's Home feed. A niche fan sits on the
short-video surface instead: Instagram Reels, TikTok For You, YouTube Shorts (owner decision, gap map theme 10).

``start_browse`` replaces the old "poster._back_to_feed()" call in ``sitting.py``:
1. It always runs the poster's own ``_back_to_feed()`` first (exits LIVE, profile pages, viewers).
2. If the new surface is on for this platform, it taps the target tab and checks it (``selected`` flag first,
   the tab label as a weaker proof).
3. On ANY failure it runs the old ``_back_to_feed()`` again and returns; the browse still runs. A broken surface
   step never stops a post.

Switches (default to the NEW surface and niche skip since the live proof of 2026-12-14; ``DEFAULT_SURFACES`` / ``DEFAULT_NICHE_SKIP``):
- ``upload_sandwich.browse_surface`` in the sitting JSON: one string (``"new"`` / ``"old"``) or a per-platform dict
  ``{"instagram": "reels", "tiktok": "foryou", "youtube": "shorts"}``. ``"home"`` is the old behavior.
- ``upload_sandwich.browse_niche_skip`` (bool): niche watching in ``engage`` (``browse_niche.py``).
- Environment overrides (win over the JSON): ``ROBOTAPP_BROWSE_SURFACE`` (``new``, ``old`` or
  ``instagram=reels,tiktok=foryou,youtube=home``), ``ROBOTAPP_BROWSE_NICHE_SKIP`` (1/0).
- ``ROBOTAPP_BROWSE_IN_DRY_RUN=1`` (a test hook): a ``--dry-run`` sitting also runs the browse before and after the
  dry post, so a rehearsal can prove the browse. Default OFF: dry runs stay as they were (the NFP bench relies on it).
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from .ui import Element

log = logging.getLogger("robotapp")

PLATFORMS = ("instagram", "tiktok", "youtube")
OLD = "home"
NEW_SURFACE = {"instagram": "reels", "tiktok": "foryou", "youtube": "shorts"}

# The shipped defaults. Switched to the new surface and niche skip after the live proof (S7 Part A, 2026-12-14:
# instagram/youtube selected, tiktok selected on the 2nd run; the cold-start miss falls back to the old browse).
DEFAULT_SURFACES: dict[str, str] = dict(NEW_SURFACE)
DEFAULT_NICHE_SKIP = True
DEFAULT_IN_DRY_RUN = False

ENV_SURFACE = "ROBOTAPP_BROWSE_SURFACE"
ENV_NICHE = "ROBOTAPP_BROWSE_NICHE_SKIP"
ENV_DRY = "ROBOTAPP_BROWSE_IN_DRY_RUN"

_TRUE = ("1", "true", "yes", "on")
_FALSE = ("0", "false", "no", "off")


def _bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    cleaned = str(value).strip().lower() if value is not None else ""
    if cleaned in _TRUE:
        return True
    if cleaned in _FALSE:
        return False
    return default


def _surface_for(platform: str, word: str) -> str | None:
    """One surface word for one platform: the new surface, ``home``, or None for a word we do not know."""
    w = (word or "").strip().lower()
    if w in ("home", "old", "off", "feed", ""):
        return OLD
    if w in ("new", "on") or w == NEW_SURFACE.get(platform):
        return NEW_SURFACE[platform]
    return None


def _parse_surfaces(raw, base: dict[str, str]) -> dict[str, str]:
    """Apply a JSON value or an env string on top of ``base``. Unknown words keep the base (the old behavior)."""
    out = dict(base)
    if raw is None:
        return out
    pairs: dict[str, str] = {}
    if isinstance(raw, Mapping):
        pairs = {str(k).strip().lower(): str(v) for k, v in raw.items()}
    else:
        text = str(raw).strip()
        if "=" in text:
            for part in text.replace(";", ",").split(","):
                if "=" in part:
                    k, _, v = part.partition("=")
                    pairs[k.strip().lower()] = v.strip()
        elif text:
            pairs = {p: text for p in PLATFORMS}
    for platform, word in pairs.items():
        if platform not in PLATFORMS:
            continue
        got = _surface_for(platform, word)
        if got is None:
            log.warning("browse: unknown surface %r for %s; keeping %s", word, platform, out[platform])
            continue
        out[platform] = got
    return out


@dataclass
class BrowseConfig:
    """The resolved switches for one sitting."""

    surfaces: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_SURFACES))
    niche_skip: bool = DEFAULT_NICHE_SKIP
    in_dry_run: bool = DEFAULT_IN_DRY_RUN

    def surface_for(self, platform: str) -> str:
        return self.surfaces.get(platform, OLD)

    @classmethod
    def resolve(cls, raw: Mapping | None = None, env: Mapping[str, str] | None = None) -> "BrowseConfig":
        """Defaults, then the sitting JSON (``raw``: the keys of ``upload_sandwich``), then the environment."""
        env = os.environ if env is None else env
        raw = raw or {}
        surfaces = _parse_surfaces(raw.get("browse_surface"), DEFAULT_SURFACES)
        niche = _bool(raw.get("browse_niche_skip"), DEFAULT_NICHE_SKIP) if "browse_niche_skip" in raw else DEFAULT_NICHE_SKIP
        dry = DEFAULT_IN_DRY_RUN
        if env.get(ENV_SURFACE):
            surfaces = _parse_surfaces(env.get(ENV_SURFACE), surfaces)
        if env.get(ENV_NICHE):
            niche = _bool(env.get(ENV_NICHE), niche)
        if env.get(ENV_DRY):
            dry = _bool(env.get(ENV_DRY), dry)
        return cls(surfaces=surfaces, niche_skip=niche, in_dry_run=dry)


@dataclass
class SurfaceResult:
    platform: str
    wanted: str
    reached: str
    proof: str
    fallback: bool = False
    detail: str = ""

    def as_event(self, phase: str, job: str = "", post: str = "") -> dict:
        return {
            "t": "info", "name": "browse_surface", "job": job, "post": post, "phase": phase,
            "platform": self.platform, "wanted": self.wanted, "reached": self.reached,
            "proof": self.proof, "fallback": self.fallback, "detail": self.detail,
        }


class SurfaceNotReached(RuntimeError):
    """The target tab was missing or did not show as selected after the tap."""


# --- tab finding -----------------------------------------------------------------------------------------------------
_TAB = {
    # platform: (tab label, band of the screen the tab lives in)
    "instagram": ("Reels", "bottom"),
    "tiktok": ("For You", "top"),
    "youtube": ("Shorts", "bottom"),
}


def _app_elements(els: list[Element]) -> list[Element]:
    return [e for e in els if not (e.resource_id or "").startswith("com.android.systemui:")]


def _find_tab(els: list[Element], height: int, label: str, band: str) -> Element | None:
    for e in _app_elements(els):
        if not (e.enabled and e.says(label)):
            continue
        y = e.bounds[1]
        if e.bounds == (0, 0, 0, 0):
            return e
        if band == "bottom" and y >= height * 0.85:
            return e
        if band == "top" and y <= height * 0.20:
            return e
    return None


def _tab_proof(els: list[Element], height: int, platform: str) -> tuple[Element | None, str]:
    """``(tab, proof)``; proof = ``selected`` | ``label`` (this backend never marks selection) | ``unselected`` | ``none``."""
    label, band = _TAB[platform]
    tab = _find_tab(els, height, label, band)
    if tab is None:
        return None, "none"
    if tab.selected:
        return tab, "selected"
    # Some tab elements carry the flag on a child or parent node: any app element with the label and selected=True.
    if any(e.selected and e.says(label) for e in _app_elements(els)):
        return tab, "selected"
    if not any(e.selected for e in _app_elements(els)):
        return tab, "label"
    return tab, "unselected"


def _home_visible(platform: str, els: list[Element]) -> bool:
    """True when the platform's Home-feed signature still matches (the old landing screen)."""
    if platform == "instagram":
        from .post.instagram import HOME
    elif platform == "tiktok":
        from .post.tiktok import HOME
    else:
        from .post.youtube import HOME
    return bool(HOME.matches(els))


def _read(screen) -> list[Element]:
    return list(screen.elements() or [])


def _screen_height(screen) -> int:
    try:
        return int(screen.size()[1])
    except Exception:  # noqa: BLE001
        return 2400


def reach_surface(
    platform: str,
    screen,
    *,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    wait_s: float = 3.0,
) -> tuple[str, str]:
    """Tap the target tab and check it. Returns ``(surface, proof)`` or raises :class:`SurfaceNotReached`."""
    wanted = NEW_SURFACE[platform]
    label, _band = _TAB[platform]
    height = _screen_height(screen)
    els = _read(screen)
    tab, proof = _tab_proof(els, height, platform)
    if proof == "selected":
        return wanted, "selected"
    if platform == "tiktok":
        # TikTok keeps the top tabs on the feed. If the For You label is there and this backend cannot tell which
        # tab is selected, accept the label (the old check was weaker). Never tap blindly: it refreshes the feed.
        if tab is None:
            return OLD, "unverified"
        if proof == "label":
            return wanted, "label"
    if tab is None:
        raise SurfaceNotReached(f"no {label!r} tab on screen")
    screen.tap(tab)
    deadline = clock() + wait_s
    last_proof = proof
    while True:
        sleep(0.5)
        els = _read(screen)
        tab2, proof2 = _tab_proof(els, height, platform)
        last_proof = proof2
        if proof2 == "selected":
            return wanted, "selected"
        if proof2 == "label" and platform == "instagram" and not _home_visible(platform, els):
            return wanted, "label_home_gone"
        if proof2 == "label" and platform in ("tiktok", "youtube"):
            return wanted, "label"
        if clock() >= deadline:
            break
    raise SurfaceNotReached(f"{label!r} tab did not show as selected after the tap (last proof: {last_proof})")


def _old_back(poster, platform: str, phase: str) -> None:
    back = getattr(poster, "_back_to_feed", None)
    if not callable(back):
        return
    try:
        back()
    except Exception as exc:  # noqa: BLE001 - engage still runs; its stuck guard stays
        log.warning("sitting: %s could not return to the %s feed: %s", phase, platform, exc)


def start_browse(
    poster,
    screen,
    platform: str,
    cfg: BrowseConfig,
    *,
    phase: str,
    emit: Callable[[dict], None] | None = None,
    job: str = "",
    post: str = "",
    sleep: Callable[[float], None] = time.sleep,
) -> SurfaceResult:
    """Put the app on its browse surface before ``engage``. Never raises; never leaves the app worse than before."""
    wanted = cfg.surface_for(platform)
    if wanted == OLD or platform not in NEW_SURFACE:
        _old_back(poster, platform, phase)
        return SurfaceResult(platform, OLD, OLD, "old")
    _old_back(poster, platform, phase)  # exits LIVE, profile pages and viewers first
    try:
        reached, proof = reach_surface(platform, screen, sleep=sleep)
        result = SurfaceResult(platform, wanted, reached, proof)
    except Exception as exc:  # noqa: BLE001 - a surface fault must never stop the browse or the post
        log.warning("browse: %s %s surface not reached (%s); falling back to the Home feed", phase, platform, exc)
        _old_back(poster, platform, phase)
        result = SurfaceResult(platform, wanted, OLD, "fallback", fallback=True, detail=str(exc)[:160])
    log.info(
        "browse: %s %s wanted=%s reached=%s proof=%s fallback=%s",
        phase, platform, result.wanted, result.reached, result.proof, result.fallback,
    )
    if emit is not None:
        try:
            emit(result.as_event(phase, job, post))
        except Exception:  # noqa: BLE001
            pass
    return result
