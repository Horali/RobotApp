"""S1 warmup fix (2026-12-13): the phone edits one profile field a day and never stacks the banner on the avatar."""

from types import SimpleNamespace

from robotapp.warmup import profile_setup as ps


def _driver(cfg):
    return SimpleNamespace(spec=SimpleNamespace(profile_setup=cfg))


def test_max_fields_keeps_only_the_first_requested_field() -> None:
    cfg = {"fields": ["bio", "avatar", "name"], "max_fields": 1, "bio": "b", "avatar_path": "a.png"}
    assert ps._extract_setup(_driver(cfg))[5] == {"bio"}


def test_old_specs_without_max_fields_keep_every_field() -> None:
    assert ps._extract_setup(_driver({"fields": ["avatar", "name"]}))[5] == {"avatar", "name"}
    assert ps._extract_setup(_driver({"max_fields": None}))[5] == {"avatar", "name", "bio"}


def test_a_banner_only_day_is_judged_on_the_banner() -> None:
    ok, err = ps._evaluate_setup_verified({"banner"}, "", "", "", {"banner": True}, "b.png")
    assert ok is True and err == ""
    ok, err = ps._evaluate_setup_verified({"banner"}, "", "", "", {"banner": False}, "b.png")
    assert ok is False and "banner" in err


def test_an_avatar_day_does_not_require_a_banner() -> None:
    ok, _ = ps._evaluate_setup_verified({"avatar"}, "", "", "a.png", {"avatar": True}, "b.png")
    assert ok is True
