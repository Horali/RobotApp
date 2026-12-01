"""2026-12-01: the robot read the previous reel's link. A shortcode holds its upload time."""

from datetime import datetime, timezone

from robotapp.post import instagram as ig


def _ts(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp()


def test_shortcode_time_matches_real_posts():
    # Real links from 2026-11-30 (UTC times the posts went out).
    for url, when in [("https://www.instagram.com/reel/DgYlG3ixnmP/", "2026-11-30T23:28"),
                      ("https://www.instagram.com/reel/DgYodohgFCx/?igsh=abc", "2026-11-30T23:53"),
                      ("https://www.instagram.com/timmyclips92/reel/DgWe0f-g3i0/", "2026-11-30T03:58")]:
        assert abs(ig.shortcode_time(url) - _ts(when)) < 10 * 60


def test_not_an_instagram_link_has_no_time():
    assert ig.shortcode_time("https://example.com/x") is None


class _Poster(ig.InstagramPoster):
    def __init__(self, links):
        self.links = list(links)
        self.reads = 0

    def _read_link(self):
        self.reads += 1
        return self.links.pop(0)

    def _back_to_feed(self):
        pass


def test_an_old_link_is_read_again_until_the_new_reel_shows(monkeypatch):
    monkeypatch.setattr(ig.time, "sleep", lambda s: None)
    pressed = _ts("2026-11-30T23:52")
    p = _Poster(["https://www.instagram.com/reel/DgWe0f-g3i0/", "https://www.instagram.com/reel/DgYodohgFCx/"])
    assert p._read_new_link(pressed) == ("https://www.instagram.com/reel/DgYodohgFCx/", None)
    assert p.reads == 2


def test_only_old_links_give_no_link_and_say_why(monkeypatch):
    monkeypatch.setattr(ig.time, "sleep", lambda s: None)
    pressed = _ts("2026-12-01T05:00")
    p = _Poster(["https://www.instagram.com/reel/DgWe0f-g3i0/"] * 4)
    url, why = p._read_new_link(pressed)
    assert url is None and "older one" in why and p.reads == 4
