"""The TikTok poster stops before Post when another account is signed in (2026-12-02: G2G posts from
the owner user, where the user's personal accounts also live), and a brand can name its TikTok build."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from robotapp.post.tiktok import check_handle  # noqa: E402
from robotapp.sitting import Sitting  # noqa: E402


def test_the_same_handle_passes_in_any_case_and_with_or_without_the_at():
    check_handle("@GTwoGChannelClips", "gtwogchannelclips")
    check_handle("@x", "")          # nothing expected: nothing to compare


def test_another_account_stops_before_post():
    with pytest.raises(RuntimeError, match="signed in as @someoneelse"):
        check_handle("@someoneelse", "gtwogchannelclips")


def test_an_unreadable_handle_stops_when_one_is_expected():
    with pytest.raises(RuntimeError, match="could not read"):
        check_handle(None, "gtwogchannelclips")


def test_the_sitting_reads_the_handle_and_the_package():
    s = Sitting.from_json({"proto": 1, "job_id": "j", "user": 0, "tiktok_package": "com.ss.android.ugc.trill",
                           "posts": [{"upload_id": "u", "platform": "tiktok", "video": "x.mp4",
                                      "account_handle": "gtwogchannelclips"}]})
    assert s.tiktok_package == "com.ss.android.ugc.trill"
    assert s.posts[0].expect_handle == "gtwogchannelclips"
