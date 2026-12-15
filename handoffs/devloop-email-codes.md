# Devloop Email Codes (`@devloop.store`)

Status: active
Needs user: no
Updated: 2026-12-15 14:58 WIB
Agent: T3 Code, Gemini Neon, branch `feat/devloop-email-codes`
Touches: Devloop, ClipMaker, CustomBrowser

## Goal and why
Sign up and log in TikTok and Instagram using `@devloop.store` email aliases on both RobotApp (phone) and ClipMaker (Chameleon browser), reading OTP codes from the Devloop Cloudflare Worker KV endpoint instead of Gmail. YouTube keeps its Google accounts unchanged.

## Current state
- Baselines recorded in `Devloop` (5+5 pass), `CustomBrowser` (8/8 pass), `RobotApp` (1298/1298 pass), and `ClipMaker` (running last standalone flow script).
- `CustomBrowser-devloop-codes`: done & committed (`cb8717f`), `typecheck` clean, `test:onboarding` 12/12 passed.
- `Devloop-devloop-codes`: done & committed (`d8191a6`, `7a095c6`, `7f0e601`), `npm test` 79/79 passed (53-email replay, 0 TT/IG auto-clicks, byte-identical MLBB vs `main`, 401/404/TTL).
- `RobotApp-devloop-codes` & `ClipMaker-devloop-codes`: implementation starting next.

## Next steps
1. Implement `DevloopCodeReader`, alias maker (`make-alias`), routing, and Gmail bypass in `RobotApp-devloop-codes`.
2. Implement `DevloopCodeReader` and YAML flow routing in `ClipMaker-devloop-codes`.
3. Build and run end-to-end offline test (`alias maker -> real worker.js -> RobotApp + ClipMaker`).
4. Run DeepSeek V4.1 Flash diff reviews across all 4 repos, then deploy Devloop worker and run live smoke test.

## Open problems
- `npx wrangler whoami` in `Devloop` reported unauthenticated in non-interactive shell (`CLOUDFLARE_API_TOKEN` needed for Stage 5 deploy; checking interactive/OAuth state in Stage 5).

## Decisions and lessons (keep)
- Instagram Meta footers (`CA 94025`, `1601 Willow Road`) and Indonesian words (`kode`, `konfirmasi`) must be handled in `findCode()`.
- Phone spaces never sign in to master Gmail or `@devloop.store` Gmail profiles.

## Where to look
- `Devloop-devloop-codes/src/worker.js`, `CustomBrowser-devloop-codes/app/src/main/onboarding-runner.ts`
- `RobotApp-devloop-codes/robotapp/login/common.py`, `ClipMaker-devloop-codes/email_flow/mail_reader.py`
