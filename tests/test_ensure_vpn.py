"""cli.ensure_vpn: a space's VPN is checked (and rebuilt once) before a sitting's first post."""
from robotapp import cli, vpn
from robotapp.sitting import Sitting

UP = {"up": True, "always_on_app": vpn.SFA_PACKAGE, "lockdown": True, "detail": ""}
DOWN = {"up": False, "always_on_app": vpn.SFA_PACKAGE, "lockdown": True, "detail": ""}


def _run(monkeypatch, state, proxy_id="p1", rebuild=None):
    events = []
    monkeypatch.setattr(vpn, "vpn_state", lambda phone, user: dict(state))
    ok = cli.ensure_vpn(None, None, None, None, 10, proxy_id, events.append, rebuild=rebuild, sleep=lambda s: None)
    return ok, events


def test_up_and_locked_needs_nothing(monkeypatch):
    calls = []
    ok, events = _run(monkeypatch, UP, rebuild=lambda: calls.append(1))
    assert ok and not calls
    assert events[-1]["name"] == "vpn ok"


def test_down_is_rebuilt_once(monkeypatch):
    calls = []

    def rebuild():
        calls.append(1)
        return dict(UP)
    ok, events = _run(monkeypatch, DOWN, rebuild=rebuild)
    assert ok and calls == [1]


def test_rebuild_that_fails_stops_the_sitting(monkeypatch):
    calls = []

    def never():
        calls.append(1)
        return {"up": False, "reason": "no fetch"}
    ok, _ = _run(monkeypatch, DOWN, rebuild=never)
    assert not ok and calls == [1, 1]


def test_second_try_can_pass(monkeypatch):
    answers = iter([{"up": False}, dict(UP)])
    ok, _ = _run(monkeypatch, DOWN, rebuild=lambda: next(answers))
    assert ok

    def boom():
        raise ConnectionError("Chameleon is not reachable")
    ok, events = _run(monkeypatch, DOWN, rebuild=boom)
    assert not ok and events[-1]["name"] == "vpn rebuild"


def test_unlocked_but_up_without_proxy_still_posts(monkeypatch):
    ok, events = _run(monkeypatch, {**UP, "lockdown": False}, proxy_id="")
    assert ok
    assert any("no proxy_id" in str(e.get("reason", "")) for e in events)


def test_down_without_proxy_does_not_post(monkeypatch):
    ok, _ = _run(monkeypatch, DOWN, proxy_id="")
    assert not ok


def test_sitting_reads_proxy_id():
    body = {"proto": 1, "job_id": "j", "posts": [], "user": 10, "proxy_id": "dbe4201d"}
    assert Sitting.from_json(body).proxy_id == "dbe4201d"
    assert Sitting.from_json({**body, "proxy_id": None}).proxy_id == ""


def test_always_on_comes_back_by_itself(monkeypatch):
    states = iter([DOWN, DOWN, UP])
    monkeypatch.setattr(vpn, "vpn_state", lambda phone, user: dict(next(states)))
    calls = []
    ok = cli.ensure_vpn(None, None, None, None, 12, "p1", lambda e: None,
                        rebuild=lambda: calls.append(1), sleep=lambda s: None)
    assert ok and not calls


def test_transient_initial_unreadable_vpn_state_retries_then_enters_wait_loop(monkeypatch):
    """H-C10-7: an initial unreadable vpn_state must retry instead of skipping the 25s wait or rebuilding."""
    unreadable = {"up": False, "always_on_app": "", "lockdown": False, "sfa_alive": None, "detail": "timeout"}
    states = iter([unreadable, DOWN, DOWN, UP])
    monkeypatch.setattr(vpn, "vpn_state", lambda phone, user: dict(next(states)))
    rebuilds = []
    sleeps = []
    ok = cli.ensure_vpn(
        None, None, None, None, 11, "p1", lambda e: None,
        rebuild=lambda: rebuilds.append(1), sleep=sleeps.append,
    )
    assert ok is True
    assert rebuilds == []
    assert sum(sleeps) <= 25.0
    assert len(sleeps) >= 3



def test_vpn_check_starts_the_space_and_waits_for_always_on(monkeypatch):
    class Phone:
        started = []
        def start_user(self, user): self.started.append(user)
    states = iter([DOWN, DOWN, UP])
    monkeypatch.setattr(vpn, "vpn_state", lambda phone, user: dict(next(states)))
    phone = Phone()
    state = cli.vpn_check(phone, 12, wait_s=30, sleep=lambda s: None)
    assert phone.started == [12] and state["ready"] and state["user"] == 12


def test_vpn_check_reports_down_after_its_wait(monkeypatch):
    class Phone:
        def start_user(self, user): pass
    monkeypatch.setattr(vpn, "vpn_state", lambda phone, user: dict(DOWN))
    assert cli.vpn_check(Phone(), 10, wait_s=6, sleep=lambda s: None)["ready"] is False


def test_sfa_alive_handles_username_format():
    from robotapp.fake import FakePhone, fake_guard

    phone = FakePhone(guard=fake_guard())
    orig_shell = phone.shell

    def custom_shell(cmd, timeout=60):
        if "ps -A -o UID,ARGS" in cmd:
            return "UID ARGS\nu11_a192 io.nekohasekai.sfa\n"
        return orig_shell(cmd, timeout)

    phone.shell = custom_shell
    assert vpn.sfa_alive(phone, 11) is True
    assert vpn.sfa_alive(phone, 10) is False


def test_tap_start_if_present_handles_overlay_and_refocuses_sfa():
    from robotapp.fake import FakePhone, fake_guard
    from robotapp.ui import Element

    phone = FakePhone(guard=fake_guard())
    events = []

    class OverlayScreen:
        def __init__(self):
            self.taps = []

        def elements(self):
            return [
                Element("sing-box requests to display an overlay on the lock screen. Allow?", "", "", (0, 1800, 1080, 2000), False, True),
                Element("DENIED", "", "", (100, 2060, 420, 2152), True, True),
                Element("ALLOW", "", "", (600, 2060, 944, 2152), True, True),
            ]

        def tap(self, e):
            self.taps.append(e.text)

    sc = OverlayScreen()
    cli._tap_start_if_present(sc, events.append, phone=phone, user=11)
    assert "input tap 260 2106" in phone.commands
    assert sc.taps == []

    # Focus drifted to XOS Launcher: should bring SFA back to front.
    phone2 = FakePhone(guard=fake_guard())
    phone2.fore_app = lambda: "com.transsion.XOSLauncher"
    started = []
    phone2.start_app = lambda pkg, u=0: started.append((pkg, u))

    class HomeScreen:
        def elements(self):
            return [Element("Home", "", "", (0, 0, 100, 100), True, True)]

        def tap(self, e):
            pass

    cli._tap_start_if_present(HomeScreen(), events.append, phone=phone2, user=11)
    assert started == [(vpn.SFA_PACKAGE, 11)]

