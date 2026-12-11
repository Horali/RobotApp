"""Unit tests for media.py and upload_watch.py shell batching and metadata caches."""

from __future__ import annotations

from pathlib import Path

from robotapp import media, upload_watch


class _BatchPhone:
    SUPPORTS_SHELL_BATCH = True

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.pushed: list[str] = []

    def prop(self, name: str) -> str:
        self.calls.append(f"prop:{name}")
        return "33" if name == "ro.build.version.sdk" else ""

    def push(self, local: Path, remote: str) -> None:
        self.pushed.append(remote)

    def shell(self, command: str, timeout: int = 20) -> str:
        self.calls.append(command)
        parts = [p.strip() for p in command.split(";")]
        out: list[str] = []
        for p in parts:
            if p.startswith("echo "):
                out.append(p[5:].strip())
            elif p.startswith("content query"):
                out.append("Row: 0 _id=77, _display_name=VID_test.mp4, _size=10, duration=5000")
            elif p.startswith("pm list packages -U"):
                out.append("package:com.instagram.android uid:10123\npackage:com.zhiliaoapp.musically uid:10456")
            elif p.startswith("dumpsys notification"):
                out.append("pkg=com.instagram.android\nandroid.title=Uploading\nandroid.progress=50\nandroid.progressMax=100")
            elif "mAppUidStatsMap" in p:
                out.append("mAppUidStatsMap:\n1010123 100 10 900000 50\nmStatsMap:")
        return "\n".join(out)


def test_media_push_batches_and_caches_sdk_and_uri(tmp_path: Path) -> None:
    clip = tmp_path / "VID_test.mp4"
    clip.write_bytes(b"0123456789")
    phone = _BatchPhone()
    remote = media.push_video(phone, clip, user_id=0, name="VID_test.mp4", sanitize=False)
    assert media.android_sdk_version(phone) == 33
    assert phone.calls.count("prop:ro.build.version.sdk") == 1
    before = len(phone.calls)
    assert media.find_media_uri(phone, 0, remote) == "content://media/external/video/media/77"
    assert len(phone.calls) == before  # served from cache
    media.prune_robot_videos(phone, 0)
    assert any("rm -f" in c and "content delete" in c for c in phone.calls)


def test_upload_watch_shares_uid_cache_and_batches_notif_netstats(gate_on) -> None:
    gate_on("batched_upload_probe")   # the batched probe is OFF by default (risk 5); this test covers it ON
    phone = _BatchPhone()
    t1 = upload_watch.UploadProgressTracker()
    t2 = upload_watch.UploadProgressTracker()
    snap1 = t1.sample(phone, ["com.instagram.android"], user=10, now=1.0)
    assert t1.last_tx == 900000 and snap1["tx_source"] == "netstats"
    assert sum("dumpsys notification" in c and "mAppUidStatsMap" in c for c in phone.calls) == 1
    # Second tracker reuses the opportunistically populated per-phone UID cache (0 extra pm list calls).
    t2.sample(phone, ["com.zhiliaoapp.musically"], user=10, now=2.0)
    assert sum(c.startswith("pm list packages -U") for c in phone.calls) == 1
