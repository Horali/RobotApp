"""Grant a posting app its runtime permissions before a post, so Android never asks mid-flow.

2026-11-30: Instagram stopped on "Allow Instagram to take pictures and record video?" and the
notification ask; TikTok on its own. A dialog the flow does not expect costs the whole post, and
`pm grant` makes the question never appear. Each grant may fail (a permission the app does not
declare, an older Android): that is fine and ignored.
"""

from __future__ import annotations

import logging

log = logging.getLogger(__name__)

PERMISSIONS = (
    "android.permission.CAMERA",
    "android.permission.RECORD_AUDIO",
    "android.permission.POST_NOTIFICATIONS",
    "android.permission.READ_MEDIA_VIDEO",
    "android.permission.READ_MEDIA_IMAGES",
    "android.permission.READ_EXTERNAL_STORAGE",
)


def grant_all(phone, package: str, user: int) -> None:
    for permission in PERMISSIONS:
        try:
            phone.shell(f"pm grant --user {user} {package} {permission}")
        except Exception as exc:  # noqa: BLE001 - an undeclared permission is not a reason to stop
            log.debug("grant %s to %s (user %s) failed: %s", permission, package, user, exc)
