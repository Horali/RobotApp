# Devloop Email Codes Report (`@devloop.store`)

Prepared for Queen Hora on 2026-12-15. All code changes live in new git worktrees on branch `feat/devloop-email-codes` across four repos (`Devloop`, `RobotApp`, `ClipMaker`, `CustomBrowser`). No main folder was edited.

---

## 1. Summary of Targets

| Target | Result | Evidence |
| :--- | :--- | :--- |
| **1. Devloop Worker + Replay Suite** | **PASS** | `npm test`: **83 passed, 0 failed** (`moonton-code` 5/0, `messages` 5/0, `replay-40` 73/0). Zero auto-clicks on TikTok and Instagram emails. Returns `401` on bad tokens and `404` after the 600s TTL. MLBB and Instapaper/Heroku output matches `main` byte-for-byte. |
| **2. RobotApp (Phone)** | **PASS** | Full `pytest`: **1327 passed, 0 failed** (up from 1298). Targeted login/account/E2E suite: **83 passed, 0 failed**. Proves `--fake` and `--dry-run` TikTok/Instagram signup and login read from `DevloopCodeReader` with zero Gmail sign-in or `dumpsys notification` calls. Gmail addresses still use `GmailCodeReader`. YouTube and Google commands reject `@devloop.store`. |
| **3. ClipMaker + CustomBrowser (Laptop)** | **PASS** | ClipMaker: `test_mail_reader.py` 17/17, `test_onboard_maker.py` 10/10, `test_tiktok_flow.py` 12/12, `test_instagram_flow.py` 13/13, pytest **37 passed, 0 failed** (13 new `tests/test_devloop_mail_reader.py` tests using real `platform_flows/tiktok.yaml` and `instagram.yaml` in headless Chromium, plus 24 existing tests). CustomBrowser: `typecheck` passed, `test:onboarding` **12 passed, 0 failed** (up from 8/8 baseline). |
| **4. End-to-End Offline Scripted Run** | **PASS** | `tests/test_devloop_e2e_offline.py`: **1 passed, 0 failed, 0 skipped**. Runs alias creation (`create_and_link_alias`) -> fake Chameleon + SQLite `Registry` (YouTube Gmail preserved) -> real `Devloop/src/worker.js` in Node -> RobotApp `TikTokLogin.signup_account` -> ClipMaker `make_mail_reader` Instagram `wait_code` -> `401` bad token -> `404` after 601s TTL. |
| **5. Live Deploy + Smoke Test** | **WAITING ON USER** | `npx wrangler whoami` returned `You are not authenticated. Please run wrangler login.` and no `CLOUDFLARE_API_TOKEN` is present. Per Guard 4, deploy stopped safely without bypassing Cloudflare login. |

---

## 2. Baseline vs Final Counts

| Repo (Worktree Branch `feat/devloop-email-codes`) | Baseline (`docs/devloop-email-baseline.md`) | Final Verified Result |
| :--- | :--- | :--- |
| `Devloop-devloop-codes` | `npm test`: `moonton-code` 5/5, `messages` 5/5 (`9ec512e`) | `npm test`: **83 passed, 0 failed** (`moonton-code` 5/0, `messages` 5/0, `replay-40` 73/0) |
| `CustomBrowser-devloop-codes` | `typecheck` 0; `test:onboarding` 8/8 (`f8431d3`) | `typecheck` 0; `test:onboarding`: **12 passed, 0 failed** |
| `RobotApp-devloop-codes` | Full `pytest` 1298/1298; targeted 54/54 (`2f677aa`) | Full `pytest`: **1327 passed, 0 failed**; targeted **83 passed, 0 failed** |
| `ClipMaker-devloop-codes` | `test_mail_reader` 17/17; `test_onboard_maker` 10/10; `test_tiktok_flow` 12/12; `test_instagram_flow` 13/13; email pytest 24/24 (`617ad9d`); `run_offline.py` 20/22 (2 known pre-existing failures) | `test_mail_reader` **17/17**; `test_onboard_maker` **10/10**; `test_tiktok_flow` **12/12**; `test_instagram_flow` **13/13**; pytest **37 passed, 0 failed** |

---

## 3. Branches and Commits (All Pushed to `Horali`)

Branch name in all four repos: `feat/devloop-email-codes` (branched cleanly from `main`). Main branches were not fast-forward merged yet because Target 5 waits on `wrangler login` and `RobotApp` / `ClipMaker` main checkouts hold unrelated edits from other sessions.

### `Devloop` (base `09a36ac`)
- `9ec512e` — `docs(test): record devloop email baseline`
- `d8191a6` — `feat(mail): store verification codes in KV and serve /code endpoint`
- `7a095c6` — `test(mail): add 53-email replay suite and aggregate test runner`
- `7f0e601` — `docs(handoff): add devloop email codes pointer`
- `8afab60` — `fix(mail): harden code parsing, alias validation, and kv error handling`
- Plus final `docs(handoff): mark devloop email codes waiting on wrangler login` commit on `feat/devloop-email-codes`.

### `CustomBrowser` (base `6daeef6`)
- `f8431d3` — `docs(test): record devloop email baseline`
- `cb8717f` — `feat(email): support devloop.store aliases without gmail password`
- `91a7328` — `fix(email): preserve devloop provider default on json import`

### `RobotApp` (base `8d37d0a`)
- `2f677aa` — `docs(test): record devloop email baseline`
- `4be847f` — `docs(handoff): start devloop email codes task`
- `a8eb921` — `feat(login): add devloop email code reader and alias maker`
- `20c172e` — `test(login): add offline devloop code, alias, and e2e tests`
- `15916e3` — `fix(login): harden devloop code validation, dry-run consume, and alias guards`
- Plus final `docs(handoff): add devloop email codes final report and handoff` commit on `feat/devloop-email-codes`.

### `ClipMaker` (base `fc60f52`)
- `617ad9d` — `docs(test): record devloop email baseline`
- `5fe733d` — `docs(handoff): add devloop email codes pointer`
- `64cf9d2` — `feat(email): add devloop.store code reader and yaml flow routing`
- `aa57b37` — `test(email): add devloop code reader and yaml flow tests`
- `c0dfd39` — `fix(email): harden devloop baseline clock skew, url prefix, and daemon fallback`
- Plus final `docs(handoff): mark devloop email codes waiting on wrangler login` commit on `feat/devloop-email-codes`.

---

## 4. What Failed, Review Findings, and Fixes

1. **`wrangler` unauthenticated in shell (Target 5 blocker):** No Wrangler OAuth config or `CLOUDFLARE_API_TOKEN` exists in this session. Per Guard 4, we stopped before deploy so no auth bypass occurred.
2. **`CustomBrowser` blocked passwordless `@devloop.store` onboarding:** Chameleon `api.ts` allowed only `provider: "gmail"`, and `onboarding-runner.ts` refused to start without a saved Gmail password. Added `provider: "devloop"` and allowed empty password on TikTok/Instagram while blocking YouTube. Review finding fixed: `email_accounts.ts` `importJsonOnce()` now keeps `"devloop"` default for imported `@devloop.store` rows (`91a7328`). `npm --prefix app run test:emails` could not run standalone under `node` (it requires Electron's `electron.app`); onboarding was verified via `test:onboarding` (12/12).
3. **`Devloop` code extraction & API hardening:** DeepSeek review flagged checkout promo false positives, hyphenated subject codes (`TikTok: 123-456`), weak `to=@` validation, and unguarded `CODES_KV.get()`. All 4 were fixed and covered by tests (`8afab60`).
4. **`RobotApp` fixes:** Early regression hit `TypeError` in `GmailCodeReader.snapshot_existing(email=...)` and skipped HTTP polling in `--dry-run`; both were fixed. DeepSeek review then caught a non-tty fallback to `_poll_gmail_notification_code` in `cli.py`, missing 6-digit length enforcement on TT/IG, `--dry-run` consuming codes globally, orphan Chameleon accounts on unknown `--brand-id`, ambiguous `--profile-id` with `--platform both`, and sibling-repo dependency in `test_devloop_e2e_offline.py`. All fixed and verified (`15916e3`).
5. **`ClipMaker` fixes:** Reverted a stray `docs/change-log.md` write from `run_offline.py`. DeepSeek review flagged Fastify 400 fallback text (`additional properties`), local clock skew in `DevloopCodeReader.baseline()`, URL path prefix stripping, identity-file cleanup on config errors before `load_identity()`, and executor helper reuse. All fixed and verified (`c0dfd39`).
6. **Pre-existing ClipMaker `run_offline.py` failures (unrelated):** On clean `main` and this branch, `test_persona_queries.py` raises `PermissionError` in this sandbox and `test_phone_posts.py` needs `pytest` for `monkeypatch`.

---

## 5. Deploy Version IDs and Target 5 Steps for Queen Hora

- **Account ID:** `8a257295c7290e884d1018b1a7403682`
- **Worker name:** `verification-link-parser`
- **Zone (`devloop.store`):** `7ab0f1f3bd986bc9c397dd6bbc5a5134` (do NOT edit DNS, MX, or Email Routing rules)
- **Live rollback version ID:** `d7b2862c-5aeb-4fea-99fa-0ac6d2b16136`
- **Prior rollback version ID:** `9cedd877-0d42-490e-82b3-3ffbec777a19`
- **Rollback command if needed:** `npx wrangler rollback d7b2862c-5aeb-4fea-99fa-0ac6d2b16136`

Run these commands once in `C:\Users\child\PROJECTS\Devloop-devloop-codes` (or after merging to `Devloop` `main`):

1. Log in to Cloudflare:
   ```powershell
   npx wrangler login
   npx wrangler whoami
   npx wrangler deployments list
   ```
2. Create the KV namespace and copy the printed `id` into `wrangler.jsonc` (`"kv_namespaces": [{ "binding": "CODES_KV", "id": "<PASTE_ID>" }]`), keeping `"keep_vars": true`:
   ```powershell
   npx wrangler kv namespace create CODES_KV
   ```
3. Generate a random Bearer token, upload it via stdin (never commit or print it), and write `DEVLOOP_API_URL` and `DEVLOOP_API_TOKEN` only to gitignored `.env` files in `RobotApp` and `ClipMaker`:
   ```powershell
   $tok = python -c "import secrets; print(secrets.token_urlsafe(32))"
   $tok | npx wrangler secret put DEVLOOP_API_TOKEN
   # Put DEVLOOP_API_URL=https://verification-link-parser.<your-subdomain>.workers.dev and DEVLOOP_API_TOKEN=<same token>
   # into C:\Users\child\PROJECTS\RobotApp\.env and C:\Users\child\PROJECTS\ClipMaker\.env (both gitignored)
   Remove-Variable tok
   ```
4. Deploy **once** from a clean tree and record the new version ID:
   ```powershell
   git status -sb
   npx wrangler deploy
   npx wrangler deployments list
   ```
5. Run one live smoke test with a fresh throwaway address (send one test mail whose body says `Your verification code is 492817` from Gmail or test mailer to `smoke.oak41@devloop.store`):
   ```powershell
   # Unauthenticated check must return HTTP 401:
   curl.exe -i -H "Authorization: Bearer wrong-token" "https://verification-link-parser.<your-subdomain>.workers.dev/code?to=smoke.oak41@devloop.store"
   # Authenticated check must return HTTP 200 with {"alias":"smoke.oak41@devloop.store","sender":...,"code":"492817","time":...} (uses .env DEVLOOP_API_TOKEN without printing it):
   Set-Location C:\Users\child\PROJECTS\RobotApp
   .\.venv\Scripts\python.exe -c "from robotapp.login.devloop import DevloopCodeReader; print(DevloopCodeReader.poll_fresh_code(email='smoke.oak41@devloop.store', app='', wait_s=5))"
   ```
   Check Discord shows the code and your forward copy arrived.

---

## 6. Throwaway Live Signup Commands for Queen Hora (Guard 3)

Run only outside `06:00-10:00 WIB` when ready. Keep Chameleon open (`npm start` in `CustomBrowser\app`) and stop at any CAPTCHA/SMS check for a human to solve.

1. **Create and link a random unrelated alias** (replace `<brand-id>` and profile IDs):
   ```powershell
   .\.venv\Scripts\python.exe -m robotapp.cli account make-alias --platform both --brand-id <brand-id> --tiktok-profile-id <tt-profile-id> --instagram-profile-id <ig-profile-id>
   ```
2. **Phone dry-run then live throwaway signup** (example User 11):
   ```powershell
   .\.venv\Scripts\python.exe -m robotapp.cli account signup --app tiktok --user 11 --email <alias@devloop.store> --dry-run
   .\.venv\Scripts\python.exe -m robotapp.cli account signup --app tiktok --user 11 --email <alias@devloop.store>
   ```
3. **Laptop YAML flow dry-run then live** (in `C:\Users\child\PROJECTS\ClipMaker`):
   ```powershell
   .\.venv\Scripts\python.exe onboard_maker.py --platform instagram --profile-id <ig-profile-id> --email-account <alias@devloop.store> --identity-file <temp-id.json> --dry-run
   .\.venv\Scripts\python.exe onboard_maker.py --platform instagram --profile-id <ig-profile-id> --email-account <alias@devloop.store> --identity-file <temp-id.json>
   ```

---

## 7. Open Items

- Run `wrangler login`, create `CODES_KV`, set `DEVLOOP_API_TOKEN`, deploy `Devloop`, and pass the 1-mail live smoke test (Target 5).
- Run one throwaway live signup on TikTok/Instagram (`Section 6`).
- After Target 5 passes, fast-forward merge `feat/devloop-email-codes` into `main` across all 4 repos outside `00:00-10:00 WIB` (once unrelated edits in `RobotApp` and `ClipMaker` main checkouts are settled), delete `RobotApp/handoffs/devloop-email-codes.md` and the three `Active tasks` pointers, and push `main`.
