# Proxy research for 6 new brands (no buying)

Status: active
Needs user: no
Updated: 2026-12-16 18:56
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh

## Goal and why
Queen Hora plans 6 brands: phone = 3 US accounts (1 hers, 2 for her friend Une) + 1 Indonesian; laptop (Chameleon/Camoufox) = 2 US. Today only ONE US proxy works: us-ps-2-newyork (id dbe4201d, exit 65.195.107.138) and it is shared by Speed, Timmy and vtubers (one IP for 3 brands). The old Virginia proxy is NOT renewed (dead). Each brand needs its own clean IP; Une's must not share with hers. Find the best options. RESEARCH ONLY: never buy, never sign up, never enter payment details.

## Where to work
RobotApp main checkout, write only `docs/proxy-research-2026-12.md` and this file. Read first: `docs/proxy-vendor-ticket-2026-11-22.md`, how the phone VPN works (sing-box/SFA per Android user, robotapp/vpn.py) and how Chameleon profiles use proxies (ClipMaker daemon_client.py, CustomBrowser ProxiesView). Find which vendor the current NY proxy comes from (docs/handoffs; never print credentials).

## Steps
1. Requirements: protocol the phone (sing-box) and Chameleon need (SOCKS5/HTTP, UDP?), sticky session length, IP type (static residential/ISP vs mobile 4G/5G), US + Indonesia locations, TikTok/Instagram/YouTube reputation, payment methods usable from Indonesia (card, PayPal, crypto), budget per month.
2. Compare at least 8 vendors with real 2026 prices and terms (official pages + real user reports: Reddit, BlackHatWorld, forums). Mark facts with sources apart from opinions.
3. Recommend: best value setup for 5 US + 1 ID (or home Wi-Fi for the ID brand: list pros/cons, the owner's G2G uses home Wi-Fi), with monthly total cost, plus a cheaper and a premium option.
4. Note risks: shared/blacklisted IP ranges, ASN checks, IP-to-timezone/locale mismatch, how to test an IP before use (the leak check the phone uses).

## Done when
`docs/proxy-research-2026-12.md` (<= 200 lines) with a comparison table, sources, and a clear recommendation is pushed to RobotApp main (docs only commit), this file updated with Status waiting and "Needs user: pick a proxy option".

## Hard rules (owner, always)
- Queen Hora is away: never ask questions; decide with the safest recommended option and write the choice in this file.
- Never read or print secrets, .env values, tokens or passwords; never write them in files. Never type passwords or codes on a device; never solve a CAPTCHA (stop and log it). Never press Post/Share/Upload.
- Phone: Infinix only (wireless serial adb-0953925324001286-5g4Eab._adb-tls-connect._tcp). Never touch User 0, the Samsung (SM_*, 192.168.1.67:*) or GTA 6 Clips. Live phone tests only in User 11 (vtubers test brand, brand a3fbbea9b9fb493bb1473577aa94ad95). Take the shared PhoneLock (robotapp/window.py, data/phone.lock in the RobotApp main checkout); wait for it, never break it. Your phone priority is LOWEST, after NSF2 YouTube, NSF2 fixes and niche image check. Start under 43 C, stop at 45 C. No phone use 05:30-10:00 WIB. Never uninstall apps or clear app data.
- Laptop live tests: only vtubers Chameleon profiles; check the brand id before each launch; one laptop run at a time.
- Git: work only in your worktree and branch. Stage files by name, `git commit -- <paths>`, Conventional Commits, no AI attribution lines, push often. Never merge to main (the PM lands work). Write this task file in the MAIN checkout of its repo and push it after each step.
- Do not edit files owned by other live tasks (handoffs/nsf2-*.md, niche-*.md, laptop-warmup-parity.md).
