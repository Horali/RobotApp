"""Shared pytest safeguards for local state and external services."""

from __future__ import annotations

from pathlib import Path

import pytest

from robotapp import incidents as incidents_mod
from robotapp.config import REPO_ROOT

_PROD_INCIDENTS = (REPO_ROOT / "data" / "incidents").resolve()


@pytest.fixture(autouse=True)
def _isolate_local_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Use a test-local phone lock, window override, and runtime data directory."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "AppData" / "Local"))
    monkeypatch.setenv("ROBOTAPP_DATA", str(tmp_path / "data"))


@pytest.fixture(autouse=True)
def _isolate_prod_incidents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redirect accidental writes targeting the repo's real `data/incidents/` into `tmp_path`.

    Tests that explicitly pass their own `tmp_path` directory keep it unchanged; only calls that
    fall back to the default `Path("data/incidents")` are diverted so `robot incidents` only shows
    real phone runs.
    """
    isolated = tmp_path / "_isolated_incidents"
    orig_save = incidents_mod.save_incident
    orig_log = incidents_mod.log_unknown_popup

    def _safe_dir(target: Path) -> Path:
        try:
            resolved = Path(target).resolve()
        except OSError:
            return Path(target)
        if resolved == _PROD_INCIDENTS:
            return isolated
        return Path(target)

    def _guarded_save(incidents_dir: Path, *args, **kwargs):
        return orig_save(_safe_dir(incidents_dir), *args, **kwargs)

    def _guarded_log(incidents_dir: Path, *args, **kwargs):
        return orig_log(_safe_dir(incidents_dir), *args, **kwargs)

    monkeypatch.setattr(incidents_mod, "save_incident", _guarded_save)
    monkeypatch.setattr(incidents_mod, "log_unknown_popup", _guarded_log)


@pytest.fixture(autouse=True)
def _no_public_web_link_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """[NFP] Posters read links from the public profile with yt-dlp; a test must never reach the network."""
    monkeypatch.setenv("ROBOTAPP_NO_WEBLINK", "1")


@pytest.fixture(autouse=True)
def _safety_gates_default_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every post-Share safety gate is OFF in every test, whatever the developer's env or `.env` holds."""
    from robotapp import gates
    from robotapp.config import Settings

    monkeypatch.setattr(gates, "_settings", Settings())


@pytest.fixture
def gate_on(monkeypatch: pytest.MonkeyPatch):
    """`gate_on("fast_upload_watch")` switches one safety gate ON for the current test only."""
    from robotapp import gates

    def _on(name: str) -> None:
        assert name in gates.GATE_NAMES, name
        monkeypatch.setattr(gates._current(), name, True)

    return _on
