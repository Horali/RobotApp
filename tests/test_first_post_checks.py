from robotapp.ui import Element
from robotapp.warmup.first_post import account_health, feed_sample
from robotapp.warmup.base import WarmupSpec


def health(platform, *labels):
    return account_health(platform, [Element(text=label) for label in labels])


def test_status_requires_page_and_explicit_result():
    assert health("instagram", "No restrictions") == ""
    assert health("instagram", "Account Status", "Removed content", "Features you can't use") == ""
    assert health("instagram", "Account Status", "Your account is in good standing") == "clean"
    assert health("instagram", "Account Status", "Restrictions found", "No restrictions") == "restricted"
    assert health("tiktok", "Account Check", "Checking...") == ""
    assert health("tiktok", "Account Check", "No issues found") == "clean"
    assert health("tiktok", "Account Check", "Issues found") == "restricted"


def test_feed_takes_next_twenty_and_stops_if_a_swipe_did_not_move():
    items = iter({"id": str(n), "text": f"clip {n}"} for n in range(25))
    assert [item["id"] for item in feed_sample(lambda: next(items), lambda: True)] == list(map(str, range(20)))
    one = {"id": "same", "text": "clip"}
    assert feed_sample(lambda: one, lambda: True) == [one]
    assert feed_sample(lambda: None, lambda: True) == []


def test_first_post_check_spec_is_opt_in():
    spec = {"proto": 1, "job_id": "gate", "platform": "instagram", "profile_id": "p", "user": 11}
    assert WarmupSpec.from_json(spec).first_post_checks is None
    assert WarmupSpec.from_json({**spec, "first_post_checks": {"expected_likes": ["a", "b"]}}).first_post_checks == {
        "expected_likes": ["a", "b"],
    }
