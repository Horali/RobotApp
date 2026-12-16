# Proxy research for 6 new brands (no buying)

Status: waiting
Needs user: pick a proxy option
Updated: 2026-12-16 19:12
Agent: T3 Code, Antigravity ULTRA 2 gemini-4-neon xhigh

## Goal and why
Queen Hora plans 6 new brands: phone (Infinix) = 3 US (1 hers, 2 for friend Une) + 1 Indonesian; laptop (Chameleon/Camoufox) = 2 US. Today only `us-ps-2-newyork` (`id dbe4201d`, exit `65.195.107.138`, **Proxy-Seller** Dedicated US ISP) works, and Speed, Timmy, and vtubers share it. Virginia (`208.214.162.185`) expired. Each new brand needs its own clean static IP, and Une's 2 brands must not share IPs with Queen Hora's. Research only: never buy, sign up, enter payment details, or print credentials.

## Current state
- Research complete and pushed in `docs/proxy-research-2026-12.md` (123 lines, `<= 200` limit).
- Compared 10 Static ISP vendors + 4 Dedicated US 4G/5G Mobile benchmarks with verified `2026-12-16` official prices/terms (`Fact`) separated from `2025-2026` Reddit/BHW/Trustpilot/NodeSeek/V2EX reports (`Opinion`).
- Flagged major 2026 disqualifications: **NetNut** (FBI/Google seized `2026-07-02`), **10 IPIDEA botnet brands** (seized `2026-01-28`), **Decodo Dedicated ISP** (blocks Gmail/YouTube/Google Play with no KYC unblock), **Bright Data** (corporate KYC + SOCKS5 raw-IP block), **SOAX** (Static ISP discontinued), **DataImpulse** (no Static ISP).
- **Safest recommended option recorded (Queen Hora away):** Best Value split-vendor setup = **3 US IPs on ProxyEmpire** (`$10.50/mo`, Queen Hora's 1 phone + 2 laptop) + **2 US IPs on Proxy-Seller** (`$6.00/mo`, Une's 2 phone brands) + **Home Wi-Fi (`$0`)** for the 1 Indonesian brand (`$16.50/mo` total; or `+$3/mo` = `$19.50/mo` with 1 Proxy-Seller ID ISP if full isolation from G2G is wanted). Start with a 1-IP test order first.

## Next steps
1. Queen Hora reviews `docs/proxy-research-2026-12.md` and picks a tier: **Best Value (`$16.50-$19.50/mo`)**, **Best Value Alt Oxylabs (`~$16.50-$20/mo`, needs solo KYC)**, **Cheaper (`$14.50-$15/mo`)**, or **Premium Hybrid (`~$146-$198/mo`)**.
2. Pay from the real Indonesian IP (never a US VPN) via Jago/Jenius/BRImo Visa, USD-billed PayPal, or self-custody USDC (CoinGate dropped USDT Mar 2025) / USDT (Cryptomus).
3. Buy 1 test IP first, turn auto-replace OFF and auto-renew ON, and run the Section 5 ASN/Spur/ProxyCheck/`robot leak`/upload-speed audit within the vendor's 24h swap window before scaling to all 5 US IPs.

## Open problems
- Live Indonesia Static ISP stock and cart prices on Proxy-Seller, IPRoyal, and MarsProxies are dashboard-gated.
- Oxylabs solo KYC pass rate from Indonesia (~25% rejection overall) and Gmail/YouTube target status on Dedicated ISP need a pre-purchase support check.
- Real `sing-box` `UDP ASSOCIATE` behavior on Oxylabs, IPRoyal, and MarsProxies US ISP ports needs a 1-IP live test (Proxy-Seller docs claim UDP, but our `2026-11-22` test measured `0x07` refused).
- Hardware separation caveat: even on separate IPs, Une's 2 US brands on the same Infinix still share TEE Widevine L1 (`docs/debate/08-test-T2.md`).

## Decisions and lessons
- Current NY vendor confirmed from `ClipMaker/docs/decisions.md` (`2026-11-10`): **Proxy-Seller** Dedicated US ISP (`$3/IP/mo`, BRImo Visa, Verizon Business `AS701`, port `53` blocked, UDP `0x07`).
- Never insert an Indonesian SIM into the Infinix (`robotapp/leakcheck.py` requires `gsm.sim.state=ABSENT` for the 3 US Spaces). For mobile-grade ID isolation, use an external 4G MiFi hotspot or a separate ID ISP proxy.
- Split Queen Hora's 3 US brands and Une's 2 US brands across two vendors so they cannot land in the same `/24` subnet.
- Keep `verify_static_ip_lock()` intact: daily warmup burns `~10-20 GB/mo` per brand, so Static Residential (ISP) with `>=100 GB/IP` or unlimited FUP beats pay-per-GB rotating residential (`$150-$800/mo`).

## Where to look
- Full report: `docs/proxy-research-2026-12.md`
- Phone VPN & leak checks: `robotapp/vpn.py`, `robotapp/leakcheck.py`, `docs/proxy-udp-handoff-prompt.md`, `docs/proxy-vendor-ticket-2026-11-22.md`
- Laptop proxy code: `../CustomBrowser/app/src/daemon/{proxies,gost-relay,proxy-mux,fast-camoufox}.ts`, `../CustomBrowser/app/ui/src/ProxiesView.tsx`, `../ClipMaker/daemon_client.py`
