# Brand files: a new brand needs no code edit

Status: waiting
Needs user: no
Updated: 2026-12-16 19:48
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh
Touches: ClipMaker, CustomBrowser

## Current state
- All 5 steps DONE and pushed on `feat/brand-files` across all 3 repos; ready for PM review/merge to `main`.
- Step 1: `docs/brand-files-map.md` (`RobotApp` `4478d81`).
- Step 2: `presets/brands/schema.json`, identical stdlib `brand_files.py`, 4 converted brand JSON files (G2G, Speed, Timmy, vtubers; 273-term SHA-256 bit-exact), and `tools/sync_brand_files.py` (`RobotApp` `840bd59`, `ClipMaker` `d75d40c`).
- Step 3: RobotApp and ClipMaker readers switched to `presets/brands/*.json` with one-release fallback (`RobotApp` `2c162ec`, `ClipMaker` `52d1991`).
- Step 4: Bridge endpoints (`GET /v1/brand-files`, `GET/PUT /v1/brands/:id/brand-file`, `POST /v1/brands` auto-write + `run_setup` profile/folder fill, `DELETE /v1/brands/:id` cleanup) and Chameleon UI (`NewBrandWizard` device/email + collapsible creators/region/caps, `BrandFileCard` + 3-tab `EditBrandFileDialog`) (`ClipMaker` `fa61fb5`, `CustomBrowser` `d26c53e`).
- Step 5: RobotApp full pytest `2,188/2,188` green; ClipMaker `703` pytest passed (`7/7` `test_brand_files`, `25/25` `test_s8_laptop_rules`, `47/47` `test_bridge`, 0 drift; 5 pre-existing unrelated issues); CustomBrowser `typecheck` + `build` + `104/104` unit tests green; live User 11 vtubers TikTok `--feed-only` probe passed (`exit 0`, `brand_source=file`, `0` writes, `39.7->42.1 C`, matched `hololive_english` via `compound:hololive`, cleaned up to User 0 + `Asia/Jakarta` + lock free).

## Decisions
- Shared loader `brand_files.py` is zero-dependency and byte-for-byte identical in `RobotApp/robotapp/warmup/brand_files.py` and `ClipMaker/brand_files.py`, enforced by `tools/sync_brand_files.py --check`.
- Hard safety checks in schema validation: rejects secret-like keys, GTA 6 off-limits, User 0 for non-G2G, Samsung models, and `uncapped=true` without `test_brand=true`. `phone_space_user` allows `null` for laptop/unprovisioned brands.
- Keep `_LEGACY_BRANDS` / `laptop_rules.json` fallback for one release. Bridge isolates test brand files under `<tmp>/brands/` when `db_path` is outside `data/` so tests never pollute `presets/brands/`.
- Wizard keeps 6 steps with a compact Device & Emails box + collapsed optional details, and BrandDetailPage uses a 3-tab Edit dialog so UI stays light.

## Goal and why
Queen Hora will run 6 new brands soon (2 for her friend Une, 4 her own; phone and laptop). Today a brand's niche lives in Python: `robotapp/warmup/creators.py` BRANDS dict (names, main creator, fan pages, related creators) plus a `personas` row in `warmup.db`; `plan.py` niche_keywords/niche_match reads them. Make each brand ONE data file (e.g. `presets/brands/<brand_id>.json`, schema-checked) with: name, niche keywords and search queries, creators/fan pages, platforms (tt/ig/yt), device (phone space user id or laptop Chameleon profile ids), proxy id, email type per platform (devloop alias, gmail, google-signin), language/region, caps (or "test brand: uncapped"). Robot (phone) and laptop warmup both read it. Then the Chameleon New Brand wizard writes it.

## Where to work
- RobotApp: worktree `C:\Users\child\PROJECTS\RobotApp-brandfiles`, branch `feat/brand-files` (from origin/explore/nsf2-integration, the code that will land next).
- ClipMaker: `C:\Users\child\PROJECTS\ClipMaker-brandfiles`, branch `feat/brand-files` (laptop workers, presets/warmup, tools/sync_laptop_rules.py, bridge/brands.py).
- CustomBrowser (Chameleon app): `C:\Users\child\PROJECTS\CustomBrowser-brandfiles`, branch `feat/brand-files` (app/ui/src/fleet/NewBrandWizard.tsx, BrandDetailPage.tsx).

## Steps
1. Map every place that reads brand/niche data in the 3 repos (creators.py, plan.py, rules.py, warmup.db personas, laptop_rules.py, presets/warmup/*.json, bridge/brands.py, wizard). Write the map to `docs/brand-files-map.md` in RobotApp-brandfiles.
2. Design the JSON schema + loader (one shared loader per repo; drift check like sync_laptop_rules.py). Existing 4 brands (G2G f3a1aa5a, Speed a271b3cb, Timmy 42637bcb, vtubers a3fbbea9) must convert 1:1 with identical behaviour: prove with tests that niche_match/niche_keywords give the same results before and after.
3. Switch RobotApp and ClipMaker readers to the files; keep a fallback to the old source for one release.
4. Wizard: New Brand wizard collects the fields and writes the brand file via the bridge; an edit page for existing brands. Keep the UI simple (Queen Hora wants it "nice and not overwhelming").
5. Full test suites green in all 3 repos; one live vtubers check (feed-only probe on phone User 11 OR one short laptop vtubers run) proves the file-driven niche works.

## Done when
All 4 current brands run from brand files with identical niche results (tests), the wizard can create a 5th test brand file, suites green, one live vtubers check passes, branches pushed, this file updated.

## Hard rules (owner, always)
- Queen Hora is away: never ask questions; decide with the safest recommended option and write the choice in this file.
- Never read or print secrets, .env values, tokens or passwords; never write them in files. Never type passwords or codes on a device; never solve a CAPTCHA (stop and log it). Never press Post/Share/Upload.
- Phone: Infinix only (wireless serial adb-0953925324001286-5g4Eab._adb-tls-connect._tcp). Never touch User 0, the Samsung (SM_*, 192.168.1.67:*) or GTA 6 Clips. Live phone tests only in User 11 (vtubers test brand, brand a3fbbea9b9fb493bb1473577aa94ad95). Take the shared PhoneLock (robotapp/window.py, data/phone.lock in the RobotApp main checkout); wait for it, never break it. Your phone priority is LOWEST, after NSF2 YouTube, NSF2 fixes and niche image check. Start under 43 C, stop at 45 C. No phone use 05:30-10:00 WIB. Never uninstall apps or clear app data.
- Laptop live tests: only vtubers Chameleon profiles; check the brand id before each launch; one laptop run at a time.
- Git: work only in your worktree and branch. Stage files by name, `git commit -- <paths>`, Conventional Commits, no AI attribution lines, push often. Never merge to main (the PM lands work). Write this task file in the MAIN checkout of its repo and push it after each step.
- Do not edit files owned by other live tasks (handoffs/nsf2-*.md, niche-*.md, laptop-warmup-parity.md).
