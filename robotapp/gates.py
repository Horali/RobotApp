"""Safety gates for the post-Share speedups (all default OFF).

The perf stack (PRs #2-#9) changed the code that runs after the Share/Post tap: how often the screen is read
during the upload watch, where the post link comes from, one batched `dumpsys` probe, and the check between
posts. The real-phone dry runs stop before Share, so those paths were never seen live. Each speedup sits
behind one setting here. With the setting OFF (the default) the path behaves like `main` before the stack.
A gate turns ON only after a supervised real post (see `handoffs/perf-stack-merge.md`).

How to turn a gate on: set its env var to `1` in the process environment or in the repo `.env`.
The value is read once per process, so change it between sittings, not during one.

| Gate (Settings field)             | Env var                                    | What it changes when ON                                   |
| --------------------------------- | ------------------------------------------ | --------------------------------------------------------- |
| `fast_upload_watch`               | `ROBOTAPP_FAST_UPLOAD_WATCH`               | Upload watch reads the UI only every 10 s while the       |
|                                   |                                            | upload notification is active (notification first).       |
| `youtube_chrome_link_fallback`    | `ROBOTAPP_YOUTUBE_CHROME_LINK_FALLBACK`    | YouTube link read may paste the link into Chrome.         |
| `batched_upload_probe`            | `ROBOTAPP_BATCHED_UPLOAD_PROBE`            | One shell call reads notifications and netstats together. |
| `skip_screen_check_between_posts` | `ROBOTAPP_SKIP_SCREEN_CHECK_BETWEEN_POSTS` | `_guard_phone` skips the focus-window challenge check.    |
"""

from __future__ import annotations

from .config import Settings

GATE_NAMES: tuple[str, ...] = (
    "fast_upload_watch",
    "youtube_chrome_link_fallback",
    "batched_upload_probe",
    "skip_screen_check_between_posts",
)

_settings: Settings | None = None


def reset() -> None:
    """Forget the cached settings so the next `enabled()` call reads the environment and `.env` again."""
    global _settings
    _settings = None


def _current() -> Settings:
    global _settings
    if _settings is None:
        try:
            _settings = Settings.load()
        except Exception:  # noqa: BLE001 - an unreadable `.env` must never turn a gate ON
            _settings = Settings()
    return _settings


def enabled(name: str) -> bool:
    """True only when the named gate is switched ON. An unknown name raises, so a typo cannot read as OFF."""
    if name not in GATE_NAMES:
        raise KeyError(f"unknown safety gate: {name!r}")
    return bool(getattr(_current(), name, False))
