"""Settings and paths.

Everything comes from the environment, with a `.env` file next to the repo root as a convenience. The `.env`
holds secrets (Chameleon's bearer token), so it is git-ignored and never printed: `Settings.describe()` lists
the names it found and nothing else.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from .health import HealthConfig

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ADB = Path(r"C:\Users\child\AppData\Local\Android\Sdk\platform-tools\adb.exe")
DEFAULT_SERIAL = "192.168.1.8:5555"
DEFAULT_CHAMELEON = "http://127.0.0.1:38100"


def load_dotenv(path: Path) -> dict[str, str]:
    """A tiny `.env` reader: `KEY=value` lines, `#` comments, optional quotes. No dependency, no surprises."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def _default_env_file(repo_root: Path | None = None) -> Path:
    """Return local `.env`, falling back to the main checkout's `.env` inside a git worktree."""
    root = repo_root or REPO_ROOT
    local_env = root / ".env"
    if local_env.is_file():
        return local_env
    dot_git = root / ".git"
    if dot_git.is_file():
        try:
            raw = dot_git.read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            raw = ""
        if raw.lower().startswith("gitdir:"):
            gitdir = Path(raw.split(":", 1)[1].strip())
            if not gitdir.is_absolute():
                gitdir = (root / gitdir).resolve()
            if gitdir.parent.name == "worktrees" and gitdir.parent.parent.name == ".git":
                main_env = gitdir.parent.parent.parent / ".env"
                if main_env.is_file():
                    return main_env
    return local_env


def _env_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    cleaned = value.strip().lower()
    if cleaned in ("1", "true", "yes", "on"):
        return True
    if cleaned in ("0", "false", "no", "off"):
        return False
    return default


@dataclass
class Settings:
    adb: Path = DEFAULT_ADB
    serial: str = DEFAULT_SERIAL
    usb_serial: str = ""  # the robot phone's USB serial, so the cable fallback never touches another phone
    chameleon_url: str = DEFAULT_CHAMELEON
    chameleon_token: str = ""
    devloop_url: str = ""
    devloop_token: str = ""
    bridge_url: str = ""
    bridge_token: str = ""
    data_dir: Path = field(default_factory=lambda: REPO_ROOT / "data")
    screen_backend: str = "u2"
    adb_persistent_socket: bool = False
    skip_poster_engage_with_post_stay: bool = False
    reuse_prebrowse_app: bool = False
    # Safety gates for the post-Share speedups of the perf stack. All default OFF: with a gate OFF the path
    # behaves like `main` before the stack. See `robotapp/gates.py` for what each one changes.
    fast_upload_watch: bool = False
    youtube_chrome_link_fallback: bool = False
    batched_upload_probe: bool = False
    skip_screen_check_between_posts: bool = False
    # The robot's own clock: the 06:00-10:00 WIB rule (PLAN §7.2, §9). Not configurable on purpose.
    window_start: str = "06:00"
    window_end: str = "10:00"
    no_post_after: str = "09:55"
    health: HealthConfig = field(default_factory=HealthConfig)

    @classmethod
    def load(cls, env_file: Path | None = None) -> "Settings":
        env_override = os.environ.get("ROBOTAPP_ENV_FILE", "").strip()
        env_file = env_file or (Path(env_override) if env_override else _default_env_file())
        file_values = load_dotenv(env_file)

        def get(name: str, default: str | None = None) -> str | None:
            return os.environ.get(name, file_values.get(name, default))

        data = get("ROBOTAPP_DATA")
        backend = (get("ROBOTAPP_SCREEN_BACKEND") or "u2").strip().lower()
        if backend not in ("u2", "vision"):
            backend = "u2"
        return cls(
            adb=Path(get("ADB_PATH") or DEFAULT_ADB),
            serial=get("PHONE_SERIAL") or DEFAULT_SERIAL,
            usb_serial=get("PHONE_USB_SERIAL") or "",
            chameleon_url=(get("CHAMELEON_API_URL") or DEFAULT_CHAMELEON).rstrip("/"),
            chameleon_token=get("CHAMELEON_TOKEN") or "",
            devloop_url=(get("DEVLOOP_API_URL") or "").strip().rstrip("/"),
            devloop_token=(get("DEVLOOP_API_TOKEN") or "").strip(),
            bridge_url=(get("CLIPMAKER_BRIDGE_URL") or get("BRIDGE_URL") or "").strip().rstrip("/"),
            bridge_token=(get("CLIPMAKER_BRIDGE_TOKEN") or get("BRIDGE_TOKEN") or "").strip(),
            data_dir=Path(data) if data else REPO_ROOT / "data",
            screen_backend=backend,
            adb_persistent_socket=_env_bool(get("ROBOTAPP_ADB_PERSISTENT_SOCKET"), False),
            skip_poster_engage_with_post_stay=_env_bool(get("ROBOTAPP_SKIP_POSTER_ENGAGE_WITH_POST_STAY"), False),
            reuse_prebrowse_app=_env_bool(get("ROBOTAPP_REUSE_PREBROWSE_APP"), False),
            fast_upload_watch=_env_bool(get("ROBOTAPP_FAST_UPLOAD_WATCH"), False),
            youtube_chrome_link_fallback=_env_bool(get("ROBOTAPP_YOUTUBE_CHROME_LINK_FALLBACK"), False),
            batched_upload_probe=_env_bool(get("ROBOTAPP_BATCHED_UPLOAD_PROBE"), False),
            skip_screen_check_between_posts=_env_bool(get("ROBOTAPP_SKIP_SCREEN_CHECK_BETWEEN_POSTS"), False),
            health=HealthConfig.from_env(get),
        )

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def shots_dir(self) -> Path:
        return self.data_dir / "shots"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "robot.db"

    @property
    def bridge_outbox_path(self) -> Path:
        return self.data_dir / "bridge_outbox.jsonl"

    @property
    def query_memory_path(self) -> Path:
        return self.data_dir / "query_memory.json"

    @property
    def watched_memory_path(self) -> Path:
        return self.data_dir / "watched_videos.json"

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.logs_dir, self.shots_dir):
            path.mkdir(parents=True, exist_ok=True)

    def describe(self) -> dict[str, object]:
        """What the robot is configured with, without any secret: safe to print and to log."""
        return {
            "adb": str(self.adb),
            "serial": self.serial,
            "chameleon_url": self.chameleon_url,
            "chameleon_token": "set" if self.chameleon_token else "missing",
            "devloop_url": self.devloop_url,
            "devloop_token": "set" if self.devloop_token else "missing",
            "bridge_url": self.bridge_url,
            "bridge_token": "set" if self.bridge_token else "missing",
            "data_dir": str(self.data_dir),
            "adb_persistent_socket": self.adb_persistent_socket,
            "skip_poster_engage_with_post_stay": self.skip_poster_engage_with_post_stay,
            "reuse_prebrowse_app": self.reuse_prebrowse_app,
            "fast_upload_watch": self.fast_upload_watch,
            "youtube_chrome_link_fallback": self.youtube_chrome_link_fallback,
            "batched_upload_probe": self.batched_upload_probe,
            "skip_screen_check_between_posts": self.skip_screen_check_between_posts,
            "window": f"{self.window_start}-{self.window_end} Asia/Jakarta",
            "health": self.health.as_dict(),
        }
