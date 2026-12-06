Status: active
Needs user: no
Updated: 2026-12-06 16:53
Agent: T3 Code (Antigravity, Orchestrator Carbon)

## Goal and why
Build `robot account` CLI commands (`login`, `signup`, `logout`, `google-add`, plus `--dry-run`) for TikTok, Instagram, and YouTube in secondary spaces so new brands can log in or sign up on the Infinix phone cleanly.

## Current state
- Starting Step 0: task file created, `HANDOFF.md` updated, and `ROBOT_TEST_PASSWORD` configured in `.env`.
- Space 11 (`US 1`) exploration, `window.py` `account` mode (`10:00-23:30 WIB`), and offline tests are next.

## Next steps
1. Add `mode="account"` (`10:00-23:30 WIB`) to `window.py`, `fake.py`, and `cli.py`.
2. Explore Space 11 screens for Google, TikTok, Instagram, and YouTube with VPN up, saving sanitized XML fixtures to `tests/fixtures/accounts/` and writing `docs/android-account-ui.md`.
3. Implement `robotapp/login/common.py`, `youtube.py`, and extend `tiktok.py`, `instagram.py`, `google.py`, `journal.py`, and `cli.py` (`robot account ...`).
4. Add offline replay tests in `tests/test_account_flows.py` and pass all touched tests before live runs.
5. Run live sequence 4a-4f in Space 11 and record exact results.

## Open problems
- None yet.

## Decisions and lessons (keep)
- Never touch User 0 (except `leave_space`), User 10, User 12, or GTA 6 Clips (`a71775cde9e44208b00c71b2be00fdce`).
- Always verify Space 11 VPN is up and locked down before opening any social or Gmail app.
- Enforce at most 3 live `login`/`signup` tries per app per WIB day in `Journal`.

## Where to look
- `robotapp/cli.py`, `robotapp/login/`, `robotapp/window.py`, `docs/android-account-ui.md`
