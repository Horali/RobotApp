# Devloop Email Codes (`@devloop.store`)

Status: waiting
Needs user: Run `npx wrangler login` in `Devloop`, create `CODES_KV`, set `DEVLOOP_API_TOKEN`, deploy once, and run the live smoke test (steps in `docs/devloop-email-report.md`).
Updated: 2026-12-15 19:45 WIB
Agent: T3 Code, Gemini Neon + DeepSeek V4.1 Flash, branch `feat/devloop-email-codes`
Touches: Devloop, ClipMaker, CustomBrowser

## Goal and why
Sign up and log in to TikTok and Instagram with random `@devloop.store` email aliases on RobotApp and ClipMaker, reading 6-digit OTPs from the Devloop Worker KV API. YouTube keeps Google/Gmail accounts untouched.

## Current state
- Targets 1-4 passed offline across all 4 worktrees on `feat/devloop-email-codes`, and all 4 branches are pushed to `origin` (`Horali`).
- `Devloop`: `npm test` 83/83 passed (`8afab60`); `replay-40` 73/0, `moonton-code` 5/0, `messages` 5/0.
- `CustomBrowser`: `typecheck` passed, `test:onboarding` 12/12 passed (`91a7328`).
- `RobotApp`: full pytest 1327/1327 passed (up from 1298); targeted devloop + login + E2E 83/83 passed (`15916e3`).
- `ClipMaker`: `test_mail_reader` 17/17, `test_onboard_maker` 10/10, `test_tiktok_flow` 12/12, `test_instagram_flow` 13/13, pytest 37/37 (`c0dfd39`).
- Target 5 stopped safely per Guard 4: `npx wrangler whoami` shows no Cloudflare login.

## Next steps
1. Authenticate Wrangler (`npx wrangler login` in `C:\Users\child\PROJECTS\Devloop`), create `CODES_KV`, set `DEVLOOP_API_TOKEN`, deploy once, and run the 1-mail live smoke test (`RobotApp/docs/devloop-email-report.md`).
2. Run one throwaway live signup on a test brand (phone and/or laptop) with Queen Hora present for any CAPTCHA/SMS wall.
3. Fast-forward merge `feat/devloop-email-codes` to `main` in all 4 repos outside `00:00-10:00 WIB` once main checkouts are clean, then clean up this handoff.

## Open problems
- Cloudflare deploy and live smoke test wait on interactive `wrangler login`.
- Main checkouts of `RobotApp` (`robotapp/post/instagram.py`) and `ClipMaker` (`docs/change-log.md`, `renderer/edits/`) hold unrelated pre-existing edits from other sessions.

## Decisions and lessons (keep)
- `CustomBrowser` onboarding previously rejected passwordless accounts; updated schema (`provider: "devloop"`) and `onboarding-runner.ts` (`validateStart`/`prepareStart`) for TikTok/Instagram while blocking YouTube.
- `DevloopCodeReader` validates exact 6-digit codes for TT/IG, skips `_CONSUMED_CODES` during `--dry-run`, tracks worker `Date` header for clock skew in ClipMaker, and never falls back to Gmail/`dumpsys notification`.

## Where to look
- Final report: `docs/devloop-email-report.md`
- `Devloop/src/worker.js`, `CustomBrowser/app/src/main/onboarding-runner.ts`
- `RobotApp/robotapp/login/devloop.py`, `RobotApp/robotapp/devloop_alias.py`, `ClipMaker/email_flow/mail_reader.py`
