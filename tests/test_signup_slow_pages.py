"""Screens met on the first real sign-up behind the US proxy (2026-12-24)."""

from robotapp.fake import FakePhone
from robotapp.login.instagram import InstagramLogin
from robotapp.login.tiktok import TikTokLogin
from robotapp.ui import Element


def el(text="", desc="", clickable=True) -> Element:
    return Element(text=text, desc=desc, resource_id="", bounds=(100, 900, 900, 1000), clickable=clickable)


class Pages:
    """One page at a time; a tap on `text` opens `links[text]`."""

    def __init__(self, page, links) -> None:
        self.page, self.links, self.taps, self.drags = page, links, [], 0

    def elements(self):
        return list(self.page)

    def tap(self, e) -> None:
        self.taps.append(e.text or e.desc)
        self.page = self.links.get(e.text or e.desc, self.page)

    def drag(self, *_a, **_k) -> None:
        self.drags += 1

    def size(self):
        return 1080, 2460


def test_instagram_birthday_stops_when_the_name_page_is_already_there(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    name_page = [el("What's your name?"), el("Full name"), el("Next")]
    screen = Pages([el("What's your birthday?"), el("Birthday")], {"What's your birthday?": name_page, "Birthday": name_page})
    login = InstagramLogin(FakePhone(), screen, None)
    assert login._set_instagram_birthday(2001) is False
    assert screen.drags == 0 and "Next" not in screen.taps


def test_tiktok_create_an_account_may_ask_the_birthday_before_the_google_button(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    birthday = [el("When’s your birthday?"), el("Birthday"), el("Continue")]
    choices = [el("Sign up for TikTok"), el("Continue with Google")]
    welcome = [el("Welcome back,\ntimmyclips56"), el("Log in"), el("Create an account")]
    screen = Pages(welcome, {"Create an account": birthday, "Continue": choices})
    login = TikTokLogin(FakePhone(), screen, None)
    out = login._advance_welcome_back_for_google(welcome, action="signup", package="com.zhiliaoapp.musically", job_id="t")
    assert any(e.text == "Continue with Google" for e in out)
    assert screen.taps == ["Create an account", "Continue"]
