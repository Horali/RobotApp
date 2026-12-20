# Devloop Email Codes (`@devloop.store`)

Status: waiting
Needs user: Run `npx wrangler login` once in `Devloop-devloop-codes`, then run `.\tools\deploy_codes.ps1` (see `Devloop/docs/deploy-codes.md`).
Updated: 2026-12-17 04:55 WIB
Agent: T3 Code, Gemini 4 Neon (XHigh), branch `feat/devloop-email-codes`
Touches: Devloop, ClipMaker, CustomBrowser

## Goal and why
Sign up and log in to TikTok and Instagram with random `@devloop.store` email aliases on RobotApp and ClipMaker, reading 6-digit OTPs from the Devloop Worker KV API. YouTube keeps Google/Gmail accounts untouched.

## Current state
- Automated deploy script `Devloop/tools/deploy_codes.ps1` is ready with `-DryRun` preflight mode and live self-test (`401` -> `404` -> KV put -> `200` -> KV delete).
- `Devloop-devloop-codes` (`feat/devloop-email-codes`): `npm test` **107/107 passed** (`moonton-code` 5/0, `messages` 5/0, `replay-40` 73/0, `deploy-script` 15/0, `fake-api-readers` 9/0); `deploy_codes.ps1 -DryRun` passed.
- `RobotApp-devloop-codes` (`feat/devloop-email-codes`): Devloop + red-team + local fake-API pytest **70/70 passed** (`test_devloop_fake_api.py`, `test_devloop_codes.py`, `test_devloop_e2e_offline.py`, `test_redteam_devloop.py`).
- `ClipMaker-devloop-codes` (`feat/devloop-email-codes`): Devloop + red-team + local fake-API pytest **98/98 passed** (`test_devloop_mail_reader.py`, `test_redteam_devloop.py`, `test_devloop_fake_api.py`).
- `CustomBrowser-devloop-codes` (`feat/devloop-email-codes`): `typecheck` + `build` + **26/26 passed** (`devloop-fake-api.test.cjs`, `onboarding-runner.test.cjs`, `redteam-devloop.test.cjs`).
- Live deploy was NOT run (waiting on interactive `npx wrangler login`).

## Deploy how-to (2 commands for owner)
1. Optional offline check: `Set-Location C:\Users\child\PROJECTS\Devloop-devloop-codes; powershell -ExecutionPolicy Bypass -File .\tools\deploy_codes.ps1 -DryRun`
2. Log in once: `npx wrangler login`
3. Deploy & wire `.env` silently: `powershell -ExecutionPolicy Bypass -File .\tools\deploy_codes.ps1`
   (Reuses/creates `CODES_KV`, patches `wrangler.jsonc` keeping `keep_vars=true`, generates 256-bit `DEVLOOP_API_TOKEN` via stdin without printing it, writes `DEVLOOP_API_URL` + `DEVLOOP_API_TOKEN` to `RobotApp\.env` & `ClipMaker\.env`, deploys, and runs the live KV self-test.)
4. Commit `wrangler.jsonc` (KV ID is not a secret) and run optional 1-email check (`Devloop/docs/deploy-codes.md`). Rollback if needed: `npx wrangler rollback d7b2862c-5aeb-4fea-99fa-0ac6d2b16136`.

## Open problems
- Cloudflare live deploy waits on interactive `npx wrangler login`.
- Main checkouts are untouched; merge `feat/devloop-email-codes` to `main` across all 4 repos only after live deploy passes.

## Decisions and lessons (keep)
- Never run `wrangler login` or `wrangler deploy` unattended; never print or commit `DEVLOOP_API_TOKEN` or `.env` values.
- `deploy_codes.ps1` refuses to run if `keep_vars` is not `true`, if the Cloudflare account ID does not match `8a257295c7290e884d1018b1a7403682`, or if a target `.env` is not gitignored.
- Local fake API (`Devloop/tools/fake_codes_api.mjs`) runs the real `src/worker.js` over loopback HTTP for offline reader testing.

## Where to look
- Short how-to: `Devloop/docs/deploy-codes.md` and `Devloop/tools/deploy_codes.ps1`
- Local fake API: `Devloop/tools/fake_codes_api.mjs`
- Reader fake-API tests: `RobotApp/tests/test_devloop_fake_api.py`, `ClipMaker/tests/test_devloop_fake_api.py`, `CustomBrowser/app/tests/devloop-fake-api.test.cjs`
