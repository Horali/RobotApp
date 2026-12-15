"""The leak check must read a *fresh* trace page, never a cached one (found 2026-11-20).

Chrome kept showing a trace page from minutes earlier while the space's DNS was broken, so the
check read a believable ip=/loc= from a network that could not resolve anything. Two guards: a
cache-busting query on the URL, and the page's own `ts=` must be recent.
"""

import time

from robotapp.fake import FakeScreen, fake_guard
from robotapp.leakcheck import read_trace, trace_url
from robotapp.ui import Element

PAGE = (
    "fl=1167f8\nh=1.1.1.1\nip=208.214.162.185\nts={ts}\nvisit_scheme=https\n"
    "uag=Mozilla/5.0\ncolo=BOS\nloc=US\ntls=TLSv1.3\n"
)


class Phone:
    """Records the URLs opened; no adb."""

    def __init__(self):
        self.urls: list[str] = []

    def shell(self, command: str, timeout: int = 60) -> str:
        self.urls.append(command)
        return ""


def el(text: str) -> Element:
    return Element(text=text, bounds=(0, 0, 1080, 2000))


def test_the_url_is_unique_so_the_cache_cannot_answer() -> None:
    first, second = trace_url(1_700_000_000), trace_url(1_700_000_001)
    assert first != second
    assert first.startswith("https://1.1.1.1/cdn-cgi/trace?t=")


def test_a_fresh_page_is_read() -> None:
    phone = Phone()
    screen = FakeScreen([el(PAGE.format(ts=f"{time.time():.3f}"))])
    ip, loc, _ = read_trace(phone, screen, 11, timeout_s=2)
    assert (ip, loc) == ("208.214.162.185", "US")
    assert "?t=" in phone.urls[0]          # it asked for a live copy


def test_a_cached_page_is_not_an_answer(monkeypatch) -> None:
    # This test uses accessibility text; the fake screenshot cannot supply OCR text.
    monkeypatch.setattr("robotapp.leakcheck._ocr_trace_text", lambda screen: "")
    phone = Phone()
    old = time.time() - 3600                 # an hour old: the browser had it from before the network died
    screen = FakeScreen([el(PAGE.format(ts=f"{old:.3f}"))])
    ip, loc, text = read_trace(phone, screen, 11, timeout_s=2)
    assert (ip, loc) == (None, None)
    assert "ip=208.214.162.185" in text      # it read the page, and refused to trust it


def test_late_chrome_notification_prompt_is_dismissed(monkeypatch) -> None:
    fake_now = [1000.0]

    def fake_sleep(seconds: float) -> None:
        fake_now[0] += seconds

    monkeypatch.setattr("robotapp.ui.time.monotonic", lambda: fake_now[0])
    monkeypatch.setattr("robotapp.ui.time.sleep", fake_sleep)
    monkeypatch.setattr("robotapp.leakcheck.time.sleep", fake_sleep)

    class LatePromptScreen(FakeScreen):
        def __init__(self) -> None:
            super().__init__()
            self.dismissed = False
            self.taps: list[str] = []

        def elements(self) -> list[Element]:
            if fake_now[0] < 1006.0:
                return []
            if not self.dismissed:
                return [
                    Element(text="Chrome notifications make things easier"),
                    Element(text="No thanks", bounds=(300, 1800, 600, 1900), clickable=True),
                ]
            page = PAGE.replace("208.214.162.185", "65.195.107.138").format(ts=f"{time.time():.3f}")
            return [el(page)]

        def tap(self, element: Element) -> None:
            self.taps.append(element.text or element.desc)
            if element.text == "No thanks":
                self.dismissed = True

    phone = Phone()
    screen = LatePromptScreen()
    ip, loc, _ = read_trace(phone, screen, 10, timeout_s=5)
    assert (ip, loc) == ("65.195.107.138", "US")
    assert screen.taps == ["No thanks"]


def test_read_trace_falls_back_to_ocr_when_chrome_158_hides_webview_text(monkeypatch) -> None:
    import robotapp.leakcheck as leak_mod

    monkeypatch.setattr("robotapp.leakcheck.time.sleep", lambda s: None)
    monkeypatch.setattr(
        leak_mod,
        "_ocr_trace_text",
        lambda scr: f"f1=386f137 Ip=65.195.107.138 ts={int(time.time())}. OOO loc=US",
    )

    class Chrome158Screen(FakeScreen):
        def elements(self) -> list[Element]:
            return [Element(text="1.1.1.1/cdn-cgi/trace?", bounds=(200, 100, 800, 200))]

        def screenshot(self, path) -> None:
            pass

    ip, loc, text = read_trace(Phone(), Chrome158Screen(), 10, timeout_s=2)
    assert (ip, loc) == ("65.195.107.138", "US")
    assert "loc=US" in text


def test_read_trace_stops_at_wall_clock_deadline_when_ocr_is_slow(monkeypatch) -> None:
    import robotapp.leakcheck as leak_mod

    fake_now = [1000.0]
    ocr_calls = [0]

    def fake_ocr(scr) -> str:
        ocr_calls[0] += 1
        fake_now[0] += 20.0
        return ""

    monkeypatch.setattr("robotapp.leakcheck.time.monotonic", lambda: fake_now[0])
    monkeypatch.setattr("robotapp.leakcheck.time.sleep", lambda s: fake_now.__setitem__(0, fake_now[0] + s))
    monkeypatch.setattr(leak_mod, "_ocr_trace_text", fake_ocr)

    class BlankScreen(FakeScreen):
        def elements(self) -> list[Element]:
            return []

        def screenshot(self, path) -> None:
            pass

    ip, loc, _ = read_trace(Phone(), BlankScreen(), 0, timeout_s=30)
    assert (ip, loc) == (None, None)
    assert ocr_calls[0] <= 2
