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
    """Grant runtime permissions in a single batched shell call, cached per `(phone, user, package)`."""
    if phone is None or not package:
        return
    cache: set[tuple[int, str]] | None = getattr(phone, "_granted_permissions_cache", None)
    key = (int(user), package)
    if cache is not None and key in cache:
        return
    batched = " ; ".join(
        f"pm grant --user {user} {package} {permission} >/dev/null 2>&1" for permission in PERMISSIONS
    ) + " ; true"
    try:
        phone.shell(batched, timeout=20)
    except Exception as exc:  # noqa: BLE001 - fall back to per-permission grants if a stub rejects `;`
        log.debug("batched grant to %s (user %s) failed (%s); falling back", package, user, exc)
        for permission in PERMISSIONS:
            try:
                phone.shell(f"pm grant --user {user} {package} {permission}")
            except Exception as exc2:  # noqa: BLE001 - an undeclared permission is not a reason to stop
                log.debug("grant %s to %s (user %s) failed: %s", permission, package, user, exc2)
    try:
        if cache is None:
            cache = set()
            setattr(phone, "_granted_permissions_cache", cache)
        cache.add(key)
    except Exception:  # noqa: BLE001 - slots-only mock phones are fine without caching
        pass
