# Proxy research for 6 new brands (no budget now)

Status: waiting
Needs user: no (waiting for proxy budget; see buy-first list)
Updated: 2026-12-16 20:19
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh

## Goal and why
Owner update (`2026-12-16 20:20 WIB`): zero budget for new proxies right now. Keep the 1 working New York proxy (`us-ps-2-newyork`, `id dbe4201d`, `65.195.107.138`) for all US brands, and run the 1 Indonesia brand on home Wi-Fi (like G2G). Friend Une's 2 US phone brands are the top priority. Research only: never buy, sign up, change proxy settings, or print credentials.

## 1. Current NY proxy plan: extra sessions, ports, or IPs? (Facts)
- **No extra exit IPs and no sticky-session pool at no cost.** Current plan is **Proxy-Seller** Dedicated US ISP (`$3.00/IP/mo`, Verizon Business `AS701`; `ClipMaker/docs/decisions.md` `2026-11-10`, `https://proxy-seller.com/isp-proxy/`).
- Each ISP order allocates **strictly 1 static dedicated IPv4**. Its 2 protocol ports (HTTP `50100`, SOCKS5 `50101`) exit on the **exact same IP (`65.195.107.138`)**.
- Sticky-session suffixes (`_s_`, `_ttl_`) and rotating IP pools exist **only** on Proxy-Seller's paid **Residential** (per-GB) plan (`https://proxy-seller.com/residential-proxies/`), not on static ISP.
- Keep "100% uptime" auto-replace **OFF**: it swaps the single IP instead of adding one, breaking `verify_static_ip_lock()`. Concurrent threads per ISP IP are capped under FUP (`https://proxy-seller.com/trust-center/public-offer/`).

## 2. Ranked "buy first when money comes" list (2026 prices and sources)
1. **Priority #1 — `$3.50/mo` (or `$2.99-$3.00/mo`): 1 separate US static ISP IP for Une's 2 phone brands.** Moves Une off `us-ps-2-newyork` first. Pick **ProxyEmpire** (`$3.50/IP/mo`, 1-IP min, 100 GB FUP, no upfront KYC, zero `/24` overlap with Proxy-Seller; `https://proxyempire.io/static-residential-proxies/`). Cheaper alt: **MarsProxies** (`$2.99/IP/mo`, `$2.99` 1d test; `https://www.marsproxies.com/isp-proxies`) or **Proxy-Seller** (`~$3.00/IP/mo`, ask support for non-AS701 ASN inside 24h; `https://proxy-seller.com/isp-proxy/`).
2. **Priority #2 — `+$3.50/mo` (`$7.00/mo` total): 2nd US static ISP IP so Une's 2 brands do not share 1 IP.** One IP per Une brand via **ProxyEmpire** (`$3.50/IP`) or **Oxylabs** Dedicated ISP (`$3.30/IP` via `$15/mo` Starter credit if solo KYC passes; `https://oxylabs.io/products/isp-proxies`).
3. **Priority #3 — `+$3.50-$10.50/mo` (`$10.50-$17.50/mo` total): Dedicated US static ISP IPs for Queen Hora's 3 new US brands** (1 phone + 2 Chameleon laptop), moving them off `us-ps-2-newyork` (`ProxyEmpire` `$3.50/IP` or `Oxylabs` `$2.78-$3.30/IP` w/ AT&T/Comcast ASN pick).
4. **Priority #4 — `+$2-$4/mo` (optional): Isolate the 1 Indonesia brand from G2G** via 1 Proxy-Seller ID Static ISP (`~$3/mo`, verify live stock; `https://proxy-seller.com/isp-proxy/`) or an external 4G MiFi + `by.U`/Indosat SIM (`~$2-$4/mo`; `https://www.telkomsel.com`). Never insert an ID SIM into the Infinix.
5. **Priority #5 — Revenue-stage upgrades:** `$45-$75` OpenWrt router (`router_ssid` drops `tun0`), a `$40-$60` used Android phone (splits Une's Widevine L1 from the Infinix), or 1 US 4G/5G mobile line (`IPRoyal $130/mo`, `LTESocks ~$145/mo`, `MobileHop $180/mo` OpenVPN; `https://iproyal.com/mobile-proxies`, `https://ltesocks.io`, `https://mobilehop.com/pricing`).
- **Avoid always:** NetNut (FBI/Google seized `2026-07-02`), 10 IPIDEA botnet brands (seized `2026-01-28`), Decodo Dedicated ISP (blocks Gmail/YouTube/Play), Bright Data (corporate KYC + raw-IP SOCKS5 block), and shared `$6` plans.

## 3. Zero-cost ways to lower account linking on 1 shared IP (`$0`)
1. **Serialize all US brands — zero overlap:** Never run a phone US Space and a laptop Chameleon US profile at the same time on `us-ps-2-newyork`. Leave **15-30+ min** idle gaps between brands to avoid FUP thread caps and timing correlation.
2. **Stagger schedules and signups:** Spread posts across `06:00-10:00 WIB` (`6-10 PM EST`) in varying order. Never create or log in multiple new brands on the same day from `us-ps-2-newyork`: space new signups by **48-72+ hours** and keep max 2 login tries/day per app.
3. **Zero identity or social graph overlap:** Use unique, natural non-sequential Gmails (stop `horalixscripts3/6/7/8`), unique passwords, separate recovery emails, and 1 YouTube channel per Google account. Never cross-like, cross-follow, comment, or share drafts between brands.
4. **Strict device, Space, and browser isolation:** Use 1 Android Space per phone brand (`SIM ABSENT`, `America/New_York` TZ matching `65.195.107.138`, `en-US`, location OFF, `ipv4_only`, `always_on_vpn_lockdown=1`, zero `global http_proxy`) and 1 `pw_persistent` Chameleon profile per laptop brand (unique fingerprint seed, isolated cache, `geoip=True`, WebRTC host leaks blocked). Put the new ID brand in its own clean Space (not User 0 / G2G) with `Asia/Jakarta` TZ and no VPN.
5. **Zero content or metadata overlap:** Use distinct niches and VOD moments (enforce ClipMaker D22), strip FFmpeg SEI/EXIF metadata, use natural filenames (never `robot-*.mp4`), and keep distinct `AccountPersona` pacing and captions.
6. **Protect Une's accounts from test-batch blast radius:** Never run aggressive/spam `vtubers` tests or override switches (`ROBOTAPP_BUILD_MODE` posting, rapid retries) while Une shares `us-ps-2-newyork`. Follow full 3-day warmup and `<= 1 post/day` (Weeks 1-2). Keep laptop brands to YouTube/IG and limit phone TikTok count on the shared Infinix.

## Current state
- Full 10-vendor + 4-mobile research is pushed in `docs/proxy-research-2026-12.md` (`ef78733`).
- All 3 no-budget owner items are recorded above; ready to execute Priority #1 once budget is available.

## Next steps
1. Follow Section 3 zero-cost isolation rules immediately while sharing `us-ps-2-newyork` and home Wi-Fi.
2. When `$3.50/mo` is available, buy Priority #1 (1 US Static ISP IP for Une) from your real Indonesian IP (no US VPN), run the `docs/proxy-research-2026-12.md` Section 5 audit inside the 24h swap window, and move Une's brands onto it.

## Open problems
- Shared IP (`us-ps-2-newyork`, Verizon Business `AS701`, SOCKS5 UDP `0x07` refused) plus shared Infinix Widevine L1 (`docs/debate/08-test-T2.md`) remain active linkage risks until Priorities #1-#5 are funded.
- CoinGate dropped USDT in March 2025 (use USDC on Polygon/Arbitrum/Base) and Coinbase Commerce closed March 31, 2026; Cryptomus still takes USDT.

## Decisions and lessons
- Proxy-Seller Dedicated US ISP gives 1 static IPv4 (`65.195.107.138`) across both `50100`/`50101` ports — no free extra IPs or sticky pool.
- Priority #1 spend is isolating Une's 2 US brands on a different vendor (`ProxyEmpire` `$3.50/mo`) to avoid both IP and `/24` subnet overlap with Queen Hora's brands.

## Where to look
- Full vendor matrix, sources, and pre-use audit checklist: `docs/proxy-research-2026-12.md`
- Local proxy baseline & leak checks: `ClipMaker/docs/decisions.md` (`2026-11-10`), `robotapp/vpn.py`, `robotapp/leakcheck.py`, `docs/proxy-udp-handoff-prompt.md`
