# Proxy Research for 6 New Brands (2026-12)

Research date: `2026-12-16`. This is a research-only report. No orders, signups, or credentials appear in this file.
**Evidence labels:** `Fact` = official vendor docs, local RobotApp measurements, or dated security advisories. `Opinion` = 2025-2026 user reports from Reddit, BlackHatWorld (BHW), Trustpilot, NodeSeek, V2EX, or Proxyway.

## 1. Current Baseline and Scope (Facts)

- **6 new brands:** Phone (Infinix X6815D) = 3 US (1 Queen Hora, 2 Une) + 1 Indonesia. Laptop (Chameleon/Camoufox) = 2 US.
- **IPs needed:** **5 fresh dedicated US IPs** plus **1 Indonesia network choice** (home Wi-Fi or dedicated ID IP).
- **Current vendor:** **Proxy-Seller** Dedicated US ISP (`$3.00/IP/mo`, paid with BRImo Visa on `2026-11-10`; `ClipMaker/docs/decisions.md`).
- **Current exits:** Only `us-ps-2-newyork` (`id dbe4201d`, exit `65.195.107.138`, HTTP `50100` / SOCKS5 `50101`, Verizon Business `AS701`) works today. Speed, Timmy, and vtubers share it. `us-ps-1-virginia` (`208.214.162.185`) expired.
- **Isolation rules:** Never reuse `us-ps-2-newyork` for new brands. Never let Une's 2 US brands share an IP with Queen Hora's brands or with each other (`ClipMaker/docs/account-trust-lessons.md` Rule 2).
- **Hardware catch:** Separate IPs stop IP linkage, but Android Spaces on one Infinix still share TEE Widevine L1 (`docs/debate/08-test-T2.md`). Full hardware separation for Une requires a second phone later.

## 2. Requirements and Indonesia Payments

### Technical Requirements (Facts from Code and Local Tests)
- **Phone (`robotapp/vpn.py`, sing-box SFA 1.14.4):** Supports `socks5` and `http` with username/password auth. Prefer **SOCKS5**: our `2026-11-22` test (`docs/proxy-udp-handoff-prompt.md`) showed TikTok login gave "No internet connection" over HTTP but reached TikTok servers over SOCKS5.
- **UDP and DNS:** `vpn.py` enforces `ipv4_only`, routes DNS via DoH TCP/443 (`1.1.1.1`), and rejects QUIC plus UDP `80/443`. TCP-only SOCKS5 works today. Real SOCKS5 `UDP ASSOCIATE` is a strong bonus for Chameleon `gost` `udpRelay` and future OpenWrt `router_ssid` (`PassWall2`).
- **Laptop (Chameleon / Camoufox):** Supports `http`, `https`, and `socks5` with user/pass (`CustomBrowser` `proxies.ts`, `ProxiesView.tsx`). `ProxyMux` handles TCP; `gost` v3 relays SOCKS5 UDP (`gost-relay.ts`). `fast-camoufox.ts` aligns timezone and locale to the exit IP.
- **Static IP and bandwidth:** `vpn.py:verify_static_ip_lock()` rejects any IP or city change across sessions. You need **permanent dedicated static IPv4** with auto-replace OFF. Daily warmup and uploads use `~10-20 GB/mo` per brand (`50-100 GB/mo` for 5 US brands). Pay-per-GB rotating residential (`$3-$8/GB`) costs `$150-$800/mo` and breaks static-IP lock. Upload speed must exceed `60 KB/s` (`MIN_VPN_UPLOAD_KBPS`; healthy `~400 KB/s`).
- **Target access:** Proxies must allow TikTok, Instagram, YouTube, Gmail, and Google Play without default category blocks.

### Payment Methods Usable from Indonesia (2025-2026 Facts and Opinions)
- **Indonesian debit cards:** Queen Hora's BRImo Visa worked on Proxy-Seller (`Fact`). `r/indonesia` and `r/finansial` users (`Opinion`) report **Bank Jago Visa (USD Pocket)** and **Jenius Visa** pass international Stripe 3DS checks more reliably than BCA Mastercard or BRI. Always pay from your real Indonesian IP (never a US VPN) to prevent Stripe Radar blocks.
- **PayPal Indonesia:** Accepted by most vendors (`Fact`). Set billing currency to USD on the linked card to avoid PayPal's `3-4%` FX fee (`Fact`). Note: IPRoyal mandates iDenfy KYC for PayPal (`Fact`).
- **Crypto (critical 2025-2026 cutoffs, Facts):** Buy on OJK-licensed **Tokocrypto, Indodax, or Pintu**, withdraw to a self-custody wallet, then pay the invoice. **CoinGate ended USDT support in March 2025** — use **USDC** (Polygon/Arbitrum/Base) on Decodo, MarsProxies, and Proxy-Cheap. **Cryptomus** accepts **USDT** (BEP20/Polygon/TRC20) on Proxy-Seller and MobileHop. **Coinbase Commerce shut down on March 31, 2026.**

## 3. 2026 Vendor Comparison

### A. Static Residential / ISP Vendors (10 Vendors, Verified `2026-12-16`)

| Vendor | 2026 Dedicated US Price (5 IPs/mo) | Min Order & Bandwidth (Fact) | Protocols & UDP (Fact) | ID Static ISP (Fact) | ID Payments & KYC (Fact) | 2025-2026 User Reports (Opinion) |
|---|---|---|---|---|---|---|
| **Proxy-Seller** *(current)* | `~$3.00/IP` (`~$15.00/mo`) | 1 IP; unlimited FUP | HTTP/S, SOCKS5; docs claim UDP, **local test `0x07` refused** | Listed (check live stock) | Card, PayPal, Crypto (Cryptomus USDT); low KYC | Fast 24h chat swaps; Verizon Business `AS701` & geo issues; Trustpilot warning banner |
| **ProxyEmpire** | `$3.50/IP` (`$17.50/mo`) | 1 IP; 100 GB/IP/mo FUP | HTTP/S, SOCKS5; **TCP-only** on Static ISP | **No** (24 countries; no ID) | Card, PayPal (Paddle), Crypto (+5% fee); no upfront KYC | Cleanest mid-tier reviews (4.3-4.6 TP); steady IG/YT; country-only (no city/ASN pick) |
| **MarsProxies** | `$2.90/IP` (`$14.50/mo`; `$2.99` 1d test) | 1 IP; unlimited | HTTP/S, SOCKS5; ISP UDP **unverified** | Unverified (~30 ISP hubs; check cart) | Card, PayPal, Crypto (CoinGate USDC); low KYC | Fast & cheap; BHW reported US->China IG geo bug; strict no-refund policy |
| **IPRoyal** | `$2.70-$4.00/IP` (`~$13.50-$20/mo`) | 1 IP; 100 GB/IP pooled (throttle after) | HTTP/S, SOCKS5; TCP+UDP documented | Dashboard-gated (31+ hubs) | Card, Crypto (25+ coins); **PayPal needs iDenfy KYC** | BHW/Reddit report Cogent/hosting ASNs & US stockouts; TP warning banner; streaming/SMTP blocks pre-KYC |
| **Oxylabs** | `$2.78-$3.30/IP` (`~$16.50-$20/mo` via `$15` Starter+top-up) | Credit plan (`$15/mo` min); unlimited (throttle >100 GB/IP) | HTTP/S, SOCKS5 (`disp:8000`); **TCP+UDP documented** | Not confirmed self-serve | Card, PayPal, Apple/Google Pay; **no crypto**; **~25% KYC reject** | High uptime; free AT&T/Comcast/Cox ASN pick; confirm Gmail/YT unblocked before paying |
| **Rayobyte** | `$5.00/IP` (`$25.00/mo`) | **5 IPs**; unlimited FUP | HTTP/S, SOCKS5; **TCP-only** on Static ISP | **No** (6 Western countries only) | Card, PayPal; **no crypto**; Sumsub KYC risk | Stable US static; lower Trustpilot (3.5/5) on billing/cancel friction; 2-day refund |
| **Decodo** *(ex-Smartproxy)* | `$9.99`/3 IPs or `$29`/10 IPs (no 5-IP tier) | 3 or 10 IPs; unlimited FUP | HTTP/S, SOCKS5 TCP+UDP; **only ports 80/443/563/8443/43** | **No** (22 countries; no ID) | Card, PayPal, Alipay, CoinGate (limited on Pay/IP) | **DISQUALIFIED:** blocks Gmail, YouTube, & Google Play on Dedicated ISP with **no KYC unblock** |
| **Webshare** | `$2.10/IP` (`$42.00/mo` min) | **20 IPs** Dedicated; 250 GB base | HTTP, SOCKS5; **no UDP** (`400` error) | Dashboard-only (uncertain) | Card (3DS Stripe); **no PayPal, no crypto** | Weakest TikTok/IG IPQS scores; datacenter backend flags; shared `$6` tier burns accounts |
| **Proxy-Cheap** | `$2.87/IP` Ded (`$14.35/mo`); `$7.99` Prem | 1 IP; Ded unlimited (Basic=shared+1 GB) | HTTP/S, SOCKS5; **UDP documented** on Static | **Yes** (66 countries; stock varies) | Card, PayPal, CoinGate (USDC) + fees; **no refund if KYC fails** | **HIGH RISK:** 2.5-2.7 Trustpilot; BHW reports 80-90+ fraud scores & sudden rotations |
| **Bright Data** | `~$3.50/IP` (`~$35/mo` min) | **10 IPs**; 100 GB/IP FUP + overage | HTTP/S, SOCKS5 (`22228`); **no HTTP/3 & blocks raw IPs** | Listed (35 hubs; check stock) | Card, PayPal, Alipay, Payoneer; **no crypto**; **corporate KYC** | **BLOCKED for solo buyer:** personal email limited; raw-IP SOCKS5 block breaks `sing-box` TUN |

### B. Dedicated US 4G/5G Mobile Benchmarks (Premium Tier)

| Vendor | 2026 Dedicated US Price | Bandwidth & Rotation (Fact) | Protocols & UDP (Fact) | Payments & Operator Notes |
|---|---|---|---|---|
| **IPRoyal Mobile** | `$130/mo` (`$117` @ 90d) | Unlimited (`~30 GB/day` FUP); sticky/API (6m US cooldown) | HTTP/S, SOCKS5 (TCP/UDP); no native OVPN | Card, Crypto, PayPal (KYC); clean dedicated US SIM |
| **LTESocks** | `~$145/mo` (private US) | Unlimited; timer or link rotation | HTTP/S, SOCKS5, **UDP** | Card, Crypto; strong BHW TikTok feedback (~4.5 TP) |
| **MobileHop** | `$180/mo` SingleHop (`$225` MultiHop) | Unlimited; sticky, API, or timer | HTTP, SOCKS5, **UDP**, **native OpenVPN** | **Crypto (Cryptomus) = no KYC**; Card/PayPal need KYC |
| **ProxyEmpire Mobile** | `$125/mo` multi-country; `$250/mo` US 5G | Unlimited (carrier FUP); sticky/API | HTTP/S, SOCKS5 (UDP on mobile) | Card/PayPal (Paddle), Crypto (+5%); strong support |

*(AirProxy is Italy-only. The Social Proxy reaches `€300-€350/mo` with weak ~2.5/5 Trustpilot. Dual-ISP US VPSes like LisaHost cost `$6-$12/mo` per VPS, or `$30-$60/mo` for 5, with native WireGuard UDP, but NodeSeek/V2EX operators warn of "fake Dual-ISP" blocks and `/24` neighbor poisoning.)*

### C. Disqualified / Do-Not-Use Vendors (2026 Facts)
- **NetNut — SEIZED (`2026-07-02`):** FBI and Google Threat Intelligence Group (GTIG) seized NetNut domains linked to the Popa / Badbox 2.0 botnet. Never use.
- **10 IPIDEA Takedown Brands — SEIZED (`2026-01-28`):** Google GTIG disrupted IPIDEA malware-SDK proxyware behind **IPIDEA, 922S5/922Proxy, PIA S5, LunaProxy, IP2World, 360Proxy, ABC Proxy, PY Proxy, Cherry Proxy, TabProxy** (plus Door/Galleon/Radish VPN). Never use any of them.
- **SOAX & DataImpulse:** SOAX discontinued Static ISP (`$200/mo` Builder min; P2P sticky only). DataImpulse sells no Static ISP (`30-120 min` max sticky; iDenfy KYC for crypto and UDP).

## 4. Recommendations and Monthly Totals

**Why not put all 5 US brands on Proxy-Seller alone?** Our own measurements found four catches: SOCKS5 UDP refused (`0x07`), port `53` blocked (`403`), Verizon Business `AS701` (`Business`, not consumer `isp`), and past TCP stalls / `<60 KB/s` dips. Splitting Queen Hora's 3 US brands and Une's 2 US brands across **two vendors** also prevents shared `/24` subnet overlap.

| Option | 5 US IPs Setup | 1 Indonesia Brand Setup | Monthly Total | Tradeoffs |
|---|---|---|---|---|
| **Best Value (Recommended)** | **3 US IPs on ProxyEmpire** (`$10.50`, Queen Hora: 1 phone + 2 laptop) + **2 US IPs on Proxy-Seller** (`$6.00`, Une: 2 phone; swap within 24h if non-consumer ASN) | **Home Wi-Fi (`$0`)** in its own Space, **OR +1 Proxy-Seller ID ISP (`~$3`)** for full G2G isolation | **`$16.50/mo`** (Home Wi-Fi) or **`$19.50/mo`** (with ID IP) | Zero-KYC checkout, proven payments, split subnets, no Gmail/YT blocks. TCP-only (already handled by `vpn.py`). |
| **Best Value Alt (Cleanest ASNs)** | **5 US IPs on Oxylabs Dedicated ISP** (pick AT&T/Comcast/Frontier/Cox ASNs; confirm Gmail/YT/TT/IG unblocked with support first) | Home Wi-Fi (`$0`) or Proxy-Seller ID ISP (`~$3`) | **`~$16.50-$20/mo`** (`+$3` if ID IP) | Consumer US ASNs + documented SOCKS5 UDP. Needs solo KYC approval (~25% reject rate) and no crypto option. |
| **Cheaper** | **5 US IPs on MarsProxies** (`$14.50`, run 1-day `$2.99` test first) OR **5 on Proxy-Seller** (`$15.00`) | Home Wi-Fi (`$0`) | **`$14.50-$15.00/mo`** | Lowest cost. Single-vendor subnet risk; MarsProxies has strict no-refunds and past BHW geo complaints. Never buy shared `$6` plans. |
| **Premium (Hybrid)** | **1 Dedicated US 4G/5G Mobile** (`IPRoyal $130` / `LTESocks ~$145` / `MobileHop $180` OpenVPN) for top TikTok phone brand + **4 Static ISP IPs** (`ProxyEmpire/Oxylabs ~$14`) | External 4G MiFi + `by.U`/Indosat SIM (`~$2-$4/mo`) or ID ISP (`~$3`) | **`~$146-$198/mo`** *(5 full mobile lines = `$585-$900/mo`)* | Highest TikTok/IG CGNAT trust once revenue justifies cost. Add `$45-$75` OpenWrt router (`router_ssid`) to remove `tun0`. |

### Indonesia Brand: Home Wi-Fi vs. Dedicated ID Proxy vs. External 4G MiFi
- **Hard Infinix rule (`robotapp/leakcheck.py`):** **Never insert an Indonesian SIM into the Infinix.** `check_us()` requires `gsm.sim.state=ABSENT`; an ID SIM (`MCC 510`) leaks Indonesian carrier metadata into the 3 US Spaces.
- **Home Wi-Fi (`$0/mo`, same as G2G):** *Pros:* Free, genuine Indonesian ISP (IndiHome/Biznet/MyRepublic), zero VPN `tun0`. *Cons:* Shares CGNAT IP with G2G and personal devices; CGNAT neighbors cause occasional Google CAPTCHAs; one spam ban raises linkage risk with G2G. Safe if both ID brands stay clean in separate Spaces and never cross-engage.
- **Dedicated ID Static ISP (`~$2-$4/mo`, Proxy-Seller):** *Pros:* Isolates IP from G2G with no SIM in the phone. *Cons:* Scarce live stock; some ID proxies route via Singapore or tiny ASNs — audit before use.
- **External 4G MiFi + `by.U`/Indosat SIM (`~$2-$4/mo` data + MiFi):** *Pros:* Clean Indonesian mobile carrier ASN, full G2G isolation, no SIM in the Infinix. *Cons:* Needs Wi-Fi SSID switching per Space.

### Safe Rollout Order (When Ready to Buy)
1. Pay from your real Indonesian IP (no US VPN) with Jago/Jenius/BRImo Visa, USD-billed PayPal, or self-custody USDC/USDT.
2. Buy **1 test IP first** (`ProxyEmpire $3.50`, `Proxy-Seller $3.00`, or `MarsProxies $2.99` 1-day), never all 5 blind.
3. Turn auto-replace OFF and turn auto-renew ON before expiry so each IP stays permanent.
4. Run the Section 5 audit inside the vendor's 24h swap window; replace any dirty or non-US IP immediately.
5. Add approved IPs to Chameleon (`ProxiesView`) with per-brand labels and run `robot leak` before any login.

## 5. Risks and Pre-Use IP Verification

### Main Risks
1. **Shared or botnet ranges:** Shared Static ISP plans (`Webshare $6`, `Proxy-Cheap Basic`) burn brands together. NetNut and all 10 IPIDEA brands are seized botnet pools.
2. **ASN and `/24` reputation:** Check `Dual-ISP` (`asn.type=isp` and `company.type=isp` on `ipinfo.io` / `ip2location.com`). Prefer consumer ASNs (`AT&T AS7018`, `Comcast AS7922`, `Frontier AS5650`, `Cox AS22773`) over hosting/transit (`Cogent AS174`) or heavily farmed `Verizon Business AS701` (`Opinion`). Because Scamalytics and IPQS over-flag CGNAT, trust `spur.us`, `proxycheck.io`, and live unlogged site tests first.
3. **Timezone, locale, DNS, WebRTC, and IPv6 mismatches:** Match each Space timezone (`America/New_York`, `Chicago`, `Los_Angeles`) to the proxy city across IPinfo + MaxMind + IP2Location (a 12-hour TZ clash hit `@vtubersclips90` Flag #11). Indonesian home ISPs run dual-stack IPv6: keep `ipv4_only` and `strict_route: true` in `sing-box`, Android Private DNS OFF, and never set `global http_proxy` (`Is-Mockip: 1`). On Camoufox, keep `geoip=True` and block WebRTC host leaks on TCP-only proxies.

### Pre-Use IP Test Checklist (Before Any Account Login)
1. **ASN and abuse check (laptop):** Check `ipinfo.io/<IP>`, `ip2location.com`, `spur.us` (must NOT show `RESIDENTIAL_PROXY` or VPN), `proxycheck.io` (`proxy: no`), and `ipqualityscore.com` (`recent_abuse: false`). Confirm city and timezone match across databases.
2. **Chameleon and phone leak + speed checks:**
   - Run Chameleon `POST /v1/proxies/:id/check` (`checkRelay` confirms exit IP and latency).
   - Run phone `robot leak` (`robotapp/leakcheck.py:check_us`): verify `vpn_state` up, `always_on_vpn_lockdown=1`, fresh `1.1.1.1/cdn-cgi/trace` (`ts=` current, exact `ip=`, `loc=US`), matching timezone, `SIM ABSENT`, and `location_mode=0`.
   - Run `deep_checks` (`browserleaks.com/dns` US resolvers only, `browserleaks.com/webrtc` zero home IP), `ipleak.net` (zero IPv6 leak), and `measure_vpn_upload_kbps()` (`>= 60 KB/s`, target `>= 300 KB/s`).
3. **Unlogged platform and persistence check:** Open Google Search (no instant CAPTCHA), YouTube (US region), and unlogged TikTok feed. Re-check exit IP after 24-48 hours to confirm it stays fixed before signing in.

### Unverified Items (Require Logged-In Checkout or 1-IP Live Test)
- Live Indonesia Static ISP stock and cart price on Proxy-Seller, IPRoyal, and MarsProxies (all dashboard-gated).
- Exact Oxylabs 5-IP Dedicated checkout total, solo KYC approval from Indonesia, and Gmail/YouTube target status.
- Real `sing-box` `UDP ASSOCIATE` pass rate on Oxylabs, IPRoyal, and MarsProxies live US ISP ports.

## 6. Sources

- **Local RobotApp / ClipMaker / CustomBrowser files:** `ClipMaker/docs/decisions.md` (`2026-11-10`), `ClipMaker/docs/account-trust-lessons.md`, `docs/proxy-vendor-ticket-2026-11-22.md`, `docs/proxy-udp-handoff-prompt.md`, `docs/research/robotapp-signal-audit.md`, `docs/debate/08-test-T2.md`, `robotapp/vpn.py`, `robotapp/leakcheck.py`, `CustomBrowser/app/src/daemon/{proxies,gost-relay,proxy-mux,fast-camoufox}.ts`.
- **Official vendor docs (verified `2026-12-16`):**
  - Proxy-Seller: `https://proxy-seller.com/isp-proxy/`, `https://proxy-seller.com/trust-center/return-policy/`
  - ProxyEmpire: `https://proxyempire.io/static-residential-proxies/`, `https://proxyempire.io/what-connection-protocols-do-you-support/`, `https://proxyempire.io/dedicated-mobile-proxies-4g/`
  - MarsProxies: `https://www.marsproxies.com/isp-proxies`, `https://www.marsproxies.com/pricing`
  - IPRoyal: `https://iproyal.com/isp-proxies/`, `https://iproyal.com/faq/what-is-the-fair-usage-policy/`, `https://iproyal.com/faq/are-there-any-blocked-sites-or-ports-on-isp-proxies/`, `https://iproyal.com/mobile-proxies`
  - Oxylabs: `https://oxylabs.io/products/isp-proxies`, `https://developers.oxylabs.io/proxies/dedicated-isp-proxies`
  - Rayobyte: `https://rayobyte.com/pricing/isp-proxies`, `https://rayobyte.com/locations/indonesia`
  - Decodo: `https://decodo.com/pricing/isp-proxies`, `https://help.decodo.com/residential/restricted-targets`, `https://help.decodo.com/isp-ip/available-locations`
  - Webshare, Proxy-Cheap, Bright Data, SOAX, Mobile: `https://www.webshare.io/pricing`, `https://help.webshare.io`, `https://www.proxy-cheap.com/static-residential-proxies`, `https://www.proxy-cheap.com/refund-policy`, `https://brightdata.com/pricing/isp-proxies`, `https://docs.brightdata.com/proxy-networks/socks5`, `https://soax.com/pricing`, `https://mobilehop.com/pricing`, `https://ltesocks.io`
- **Security advisories & payment/IP tool docs:**
  - IPIDEA takedown (`2026-01-28`): `https://cloud.google.com/blog/topics/threat-intelligence/disrupting-worlds-largest-residential-proxy-network-ipidea`, `https://www.bleepingcomputer.com/news/security/google-disrupts-ipidea-residential-proxy-networks-fueled-by-malware/`
  - NetNut / Popa seizure (`2026-07-02`): `https://krebsonsecurity.com/2026/07/fbi-seizes-netnut-proxy-platform-popa-botnet/`
  - Crypto & ID banks: `https://coingate.com/blog/coingate-ended-usdt-and-dai-support` (`2025-02/03`), `https://help.coinbase.com/en/commerce/managing-my-account/transitioning-from-coinbase-commerce-to-coinbase-business` (`2026-03-31`), `https://www.jago.com/id/spending/features/foreign-currency-pocket`, `https://www.jenius.com/card`, `https://www.paypal.com/id/webapps/mpp/ua/consumer-fees-full`
  - IP tools: `https://ipinfo.io/pricing`, `https://spur.us/pricing`, `https://proxycheck.io/pricing`, `https://www.ipqualityscore.com/pricing`, `https://scamalytics.com/ip/api/pricing`
- **Audits & community opinions (`2025-2026`):** Proxyway (`https://proxyway.com/reviews/soax-review` `2026-07-07`, `https://proxyway.com/reviews/proxyempire-review` `2025-07-14`), Trustpilot vendor pages, Reddit (`r/proxies`, `r/ProxyEngineering`, `r/indonesia`, `r/finansial`), BlackHatWorld, NodeSeek, V2EX.
