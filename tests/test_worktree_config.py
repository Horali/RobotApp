"""Tests for git worktree `.env` fallback in Settings.load()."""

from __future__ import annotations

from pathlib import Path

from robotapp.config import Settings, _default_env_file


def test_default_env_file_falls_back_to_main_checkout_in_worktree(tmp_path: Path) -> None:
    main_repo = tmp_path / "RobotApp"
    wt_gitdir = main_repo / ".git" / "worktrees" / "nightrun"
    wt_gitdir.mkdir(parents=True)
    main_env = main_repo / ".env"
    main_env.write_text("PHONE_USB_SERIAL=0953925324001286\n", encoding="utf-8")

    wt_repo = tmp_path / "RobotApp-nightrun"
    wt_repo.mkdir()
    (wt_repo / ".git").write_text(f"gitdir: {wt_gitdir}\n", encoding="utf-8")

    assert _default_env_file(wt_repo) == main_env

    # Local worktree .env takes priority when present.
    local_env = wt_repo / ".env"
    local_env.write_text("PHONE_USB_SERIAL=override\n", encoding="utf-8")
    assert _default_env_file(wt_repo) == local_env


def test_settings_load_explicit_env_file_skips_worktree_fallback(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("PHONE_USB_SERIAL", raising=False)
    missing = tmp_path / "missing.env"
    settings = Settings.load(env_file=missing)
    assert settings.usb_serial == ""
