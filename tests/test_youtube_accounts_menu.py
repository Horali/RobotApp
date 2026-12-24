"""Newer YouTube: "Accounts" opens a small menu that the UI dump does not show (2026-12-24)."""

from robotapp.login.youtube import YouTubeAccount
from robotapp.ui import Element

RID = "com.google.android.youtube:id/"


def el(text="", desc="", rid="", bounds=(100, 1000, 300, 1100), clickable=True) -> Element:
    return Element(text=text, desc=desc, resource_id=rid, bounds=bounds, clickable=clickable)


class MenuScreen:
    def __init__(self) -> None:
        self.page, self.taps = "you", []

    def elements(self):
        return {
            "you": [el(desc="Accounts"), el(desc="Settings"), el(desc="You", bounds=(860, 2200, 1080, 2340))],
            "menu": [],
            "settings": [el("Settings"), el("General"), el("Switch or manage account")],
            "list": [
                el("old@gmail.com", rid=RID + "email", bounds=(180, 648, 693, 747)),
                el("new@gmail.com", "new@gmail.com", rid=RID + "title", bounds=(108, 1241, 972, 1334)),
                el("Manage accounts", rid=RID + "manage_account_footer"),
            ],
        }[self.page]

    def tap(self, e) -> None:
        name = e.text or e.desc
        self.taps.append(name)
        self.page = {"Accounts": "menu", "Settings": "settings", "Switch or manage account": "list"}.get(name, self.page)

    def press_back(self) -> None:
        self.page = {"menu": "you", "settings": "you", "list": "settings"}.get(self.page, self.page)

    def size(self):
        return 1080, 2460


def test_unreadable_menu_falls_back_to_the_settings_list(monkeypatch) -> None:
    now = [0.0]
    monkeypatch.setattr("time.sleep", lambda s: now.__setitem__(0, now[0] + s))
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    screen = MenuScreen()
    youtube = YouTubeAccount(phone=None, screen=screen)
    sheet = youtube._open_accounts_sheet(12)
    assert youtube._active_sheet_email(sheet) == "old@gmail.com"
    assert screen.taps == ["Accounts", "Settings", "Switch or manage account"]
    youtube._open_you_tab(12)
    assert screen.page == "you"            # the way back out of Settings
