"""Incident bundles, the unknown-pop-up log, the XML loader, and `robot incidents` (self-healing §5)."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from robotapp import cli, incidents, ui
from robotapp.fake import FakePhone, FakeScreen, fake_guard
from robotapp.ui import Element

WIB = timezone(timedelta(hours=7))
WHEN = datetime(2026, 12, 4, 6, 14, 22, tzinfo=WIB)


def _screen() -> FakeScreen:
    return FakeScreen([
        Element(text="Continue editing this post?", bounds=(40, 900, 1040, 960)),
        Element(text="Save draft", bounds=(40, 1000, 540, 1080), clickable=True),
        Element(text="Discard", bounds=(540, 1000, 1040, 1080), clickable=True),
        Element(desc="Overview", resource_id="com.android.systemui:id/overview", bounds=(0, 2300, 100, 2400)),
        Element(text="6:14 AM", bounds=(0, 0, 100, 60)),
    ])


class _NoShot:
    """A screen whose own screenshot fails: the bundle must fall back to the phone's screencap."""

    last_xml = "<hierarchy><node text='x' bounds='[0,0][10,10]'/></hierarchy>"

    def screenshot(self, path):
        raise OSError(22, "Invalid argument")


def test_the_xml_loader_reads_a_saved_hierarchy_back_into_elements(tmp_path: Path):
    screen = _screen()
    xml = screen.dump_xml()
    path = tmp_path / "hierarchy.xml"
    path.write_text(xml, encoding="utf-8-sig")          # a BOM must not stop the replay tests
    back = ui.load_xml_fixture(path)
    assert [(e.text, e.desc, e.resource_id, e.bounds, e.clickable) for e in back] == \
           [(e.text, e.desc, e.resource_id, e.bounds, e.clickable) for e in screen.current]
    assert back[1].center == screen.current[1].center


def test_xml_special_characters_survive_the_round_trip(tmp_path: Path):
    screen = FakeScreen([Element(text='a & b < c > "d" …', desc="x&y", bounds=(1, 2, 3, 4))])
    path = tmp_path / "h.xml"
    path.write_text(screen.dump_xml(), encoding="utf-8")
    assert ui.load_xml_fixture(path)[0].text == 'a & b < c > "d" …'


def test_the_real_screen_keeps_its_last_dump():
    class _Device:
        def dump_hierarchy(self):
            return "<hierarchy><node text='Post' bounds='[0,0][10,10]' enabled='true'/></hierarchy>"

    screen = ui.U2Screen(_Device(), guard=fake_guard())
    assert screen.elements()[0].text == "Post"
    assert screen.dump_xml() == screen.device.dump_hierarchy()


def test_a_bundle_holds_the_screenshot_the_xml_and_the_record(tmp_path: Path):
    phone, screen = FakePhone(), _screen()
    bundle = incidents.save_incident(
        tmp_path / "incidents", platform="tiktok", step="caption", phase="pre_post", job_id="j1",
        upload_id="u1", brand="Speed", user=10, expected_screen="tiktok editor", trigger="ScreenTimeout",
        attempts=[{"stage": "2a", "rule": "tiktok_continue_editing", "action": "tap", "recovered": True}],
        result="recovered", reason="", screen=screen, phone=phone, now=WHEN,
    )
    assert bundle.parent == tmp_path / "incidents" / "2026-12-04"
    assert bundle.name == "061422-tiktok-caption"
    assert (bundle / "screenshot.png").read_bytes().startswith(b"\x89PNG")
    assert ui.load_xml_fixture(bundle / "hierarchy.xml")[0].text == "Continue editing this post?"
    body = json.loads((bundle / "incident.json").read_text(encoding="utf-8"))
    assert body == {
        "ts": WHEN.isoformat(), "job_id": "j1", "upload_id": "u1", "brand": "Speed", "user": 10,
        "platform": "tiktok", "step": "caption", "phase": "pre_post", "expected_screen": "tiktok editor",
        "trigger": "ScreenTimeout",
        "attempts": [{"stage": "2a", "rule": "tiktok_continue_editing", "action": "tap", "recovered": True}],
        "result": "recovered", "reason": "",
    }


def test_two_incidents_in_one_second_get_their_own_folders(tmp_path: Path):
    first = incidents.save_incident(tmp_path, platform="youtube", step="details", screen=_screen(), now=WHEN)
    second = incidents.save_incident(tmp_path, platform="youtube", step="details", screen=_screen(), now=WHEN)
    assert first.name == "061422-youtube-details" and second.name == "061422-youtube-details-2"


def test_a_failed_screen_screenshot_falls_back_to_the_phone(tmp_path: Path):
    phone = FakePhone(guard=fake_guard())
    bundle = incidents.save_incident(tmp_path, platform="instagram", step="editor", screen=_NoShot(), phone=phone,
                                     now=WHEN)
    assert (bundle / "screenshot.png").read_bytes().startswith(b"\x89PNG")
    assert phone.shots and phone.shots[0] == bundle / "screenshot.png"
    assert (bundle / "hierarchy.xml").read_text(encoding="utf-8").startswith("<hierarchy>")


def test_a_bundle_with_no_screen_still_records_the_incident(tmp_path: Path):
    bundle = incidents.save_incident(tmp_path, platform="youtube", step="details", result="failed_before_post",
                                     reason="no screen", now=WHEN)
    assert not (bundle / "screenshot.png").exists()
    assert (bundle / "hierarchy.xml").read_text(encoding="utf-8") == ""
    assert json.loads((bundle / "incident.json").read_text(encoding="utf-8"))["result"] == "failed_before_post"


def test_the_unknown_popup_log_keeps_the_dialog_and_drops_the_system_chrome(tmp_path: Path):
    record = incidents.log_unknown_popup(
        tmp_path, platform="tiktok", step="caption", incident_dir=tmp_path / "x", elements=_screen().current,
        action="dismissed: Not now", worked=True, now=WHEN,
    )
    assert record["texts"] == ["Continue editing this post?"]
    assert record["buttons"] == ["Save draft", "Discard"]      # the log records what was there, it decides nothing
    lines = (tmp_path / "new_popups.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[0]) == {
        "ts": WHEN.isoformat(), "platform": "tiktok", "step": "caption",
        "incident_dir": str(tmp_path / "x").replace("\\", "/"), "texts": record["texts"],
        "buttons": record["buttons"], "action": "dismissed: Not now", "worked": True,
    }


def test_the_summary_counts_and_the_table_lists(tmp_path: Path):
    incidents.save_incident(tmp_path, platform="tiktok", step="caption", result="recovered", screen=_screen(), now=WHEN)
    incidents.save_incident(tmp_path, platform="tiktok", step="caption", result="failed_before_post", screen=_screen(),
                            now=WHEN)
    incidents.save_incident(tmp_path, platform="youtube", step="details", result="recovered", screen=_screen(),
                            now=WHEN - timedelta(days=30))
    incidents.log_unknown_popup(tmp_path, platform="instagram", step="editor", incident_dir="d",
                                elements=_screen().current, action="back", worked=False, now=WHEN)
    summary = incidents.summarize_incidents(tmp_path, today=WHEN.date())
    assert summary["incidents"] == 2                       # the 30-day-old bundle is outside the 7 days
    assert summary["counts"]["tiktok/caption/recovered"] == {"count": 1, "recovered": 1, "failed": 0}
    assert summary["counts"]["tiktok/caption/failed_before_post"]["failed"] == 1
    assert summary["new_popups"] == 1
    table = incidents.format_incidents_table(summary)
    assert "incidents since 2026-11-27" in table and "tiktok/caption/recovered: 1" in table
    assert "back (did NOT work)" in table


def test_the_cli_reads_the_bundles_without_a_phone_or_a_lock(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv("ROBOTAPP_DATA", str(tmp_path))
    monkeypatch.delenv("ROBOTAPP_BUILD_MODE", raising=False)
    incidents.save_incident(tmp_path / "incidents", platform="youtube", step="details", result="recovered",
                            screen=_screen(), now=datetime.now(WIB))
    assert cli.main(["incidents"]) == cli.EXIT_OK
    assert "youtube/details/recovered: 1" in capsys.readouterr().out

    assert cli.main(["--json", "incidents"]) == cli.EXIT_OK
    body = json.loads(capsys.readouterr().out)
    assert body["incidents"] == 1 and body["bundles"][0]["step"] == "details"

    assert cli.main(["incidents", "--json", "--platform", "tiktok"]) == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out)["incidents"] == 0

    assert cli.main(["incidents", "--since", "2026-12-04"]) == cli.EXIT_OK
    assert "incidents since 2026-12-04" in capsys.readouterr().out

    assert cli.main(["incidents", "--since", "yesterday"]) == cli.EXIT_ERROR
    assert "--since must be YYYY-MM-DD" in capsys.readouterr().out


def test_the_cli_never_takes_the_phone_lock(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ROBOTAPP_DATA", str(tmp_path))
    monkeypatch.setattr(cli, "PhoneLock", _LockThatMustNotBeTaken)
    assert cli.main(["incidents"]) == cli.EXIT_OK


class _LockThatMustNotBeTaken:
    """Built by `main()` for every command; `acquire` is what must never happen for `incidents`."""

    def __init__(self, *a, **kw):
        pass

    def acquire(self, *a, **kw):
        raise AssertionError("incidents must not take the phone lock")

    def release(self):
        raise AssertionError("incidents must not take the phone lock")
