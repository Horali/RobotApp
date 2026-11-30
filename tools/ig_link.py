"""Read the newest Reel's link of the Instagram account in one space (when a sitting said "link not readable").

  ROBOTAPP_BUILD_MODE=1 python tools/ig_link.py <user> [tiktok]

Prints the link, or the reason it could not be read. Opens Instagram, goes Profile -> Reels -> newest
-> menu -> Copy link. It never presses Post or Share-to-feed; it only reads.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from robotapp.cli import build, enter_space, leave_space, screen_for  # noqa: E402
from robotapp.config import Settings  # noqa: E402
from robotapp.journal import Journal  # noqa: E402
from robotapp.log import setup  # noqa: E402
from robotapp.post.instagram import InstagramPoster  # noqa: E402
from robotapp.post.tiktok import TikTokPoster, tiktok_package  # noqa: E402


class _Args:
    fake = False
    json = True
    serial = None


def main() -> int:
    user = int(sys.argv[1])
    settings = Settings.load()
    setup(getattr(settings, "logs_dir", None))
    phone, _ = build(_Args(), settings)
    screen = screen_for(phone, settings)
    enter_space(phone, user)
    try:
        if len(sys.argv) > 2 and sys.argv[2] == "tiktok":
            poster = TikTokPoster(phone, screen, Journal(settings.db_path), "tt-link",
                                  package=tiktok_package(user), user=user)
        else:
            poster = InstagramPoster(phone, screen, Journal(settings.db_path), "ig-link", user=user)
        poster._open()
        time.sleep(2.0)
        link = poster._read_link()
        print(f"LINK {link}")
        return 0 if link else 1
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL {exc}")
        return 1
    finally:
        leave_space(phone)


if __name__ == "__main__":
    raise SystemExit(main())
