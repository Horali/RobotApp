# Multi-Platform Warmup (`养号` / `прогрев`), IP Hygiene & Shadowban Recovery Playbook (2024–2026)

**Evidence Base:** Synthesized from 5 dedicated multilingual research tracks (~115 primary-source queries across Chinese `知乎 / 雨果跨境 / 知无不言 / 出海笔记 / B站 / CSDN / 掘金 / V2EX / utmail.cn / ugoearn.com`, Russian `TrafficCardinal / ProTraffic / Partnerkin / CPAlenta / CPA.live / FB-Killa / ZennoLab / 4PDA / Habr / VC.ru`, and English `BlackHatWorld / Reddit / YouTube Help / Google Issue Tracker / GitHub APK RE`) combined with a line-by-line audit of Queen Hora's live presets (`ClipMaker/presets/warmup/baseline_{tiktok_4day,instagram_3day,youtube_3day}.json`) and batch telemetry (`ClipMaker/docs/account-trust-lessons.md`, `account-status-2026-12-07.md`).  
**Raw Dossiers (gitignored):** `data/research_notes/11_warmup_tiktok_cn_en.md` through `15_ip_vpn_shadowban_recovery.md`.

---

## 1. Executive Summary & Forensic Diagnosis of Your Current Batch

Every anomaly observed in the Dec 2026 test batch (`G2G`, `Speed`, `Timmy`, `vtubers`, `Loud Lobby`) maps 1-to-1 onto documented 2024–2026 anti-fraud mechanics across Chinese, Russian, and English communities:

| Account & Platform | Observed Result | Confirmed Root Cause (Cross-Community Evidence) |
| :--- | :--- | :--- |
| **G2G TikTok** (User 0, NO VPN app) | `74–91` views | Clean native owner profile (`/data/user/0`, zero `tun0`). Mild behavioral drag / cold-start hook keeps it just below the standard `200–500` seed pool (manual Samsung hit `134–159`). |
| **Timmy / Speed / vtubers TikTok** (Spaces `10/11/12` + Android `sing-box` `VpnService`) | **`0, 0, 0, 1, 0, 0`** (10/10 robot posts dead; manual Samsung Timmy got `140, 134`) | **TikTok-exclusive 4-layer stack kill (NOT warmup!):** (1) On-device `VpnService` (`tun0` + `TRANSPORT_VPN`) triggers TikTok `VPNInterceptor.java` (`Use-Vpn: 1`) + `libmetasec_ov.so` `/proc/net/dev` telemetry; (2) Secondary Android user spaces (`/data/user/10..12`) ALL share the **same global TEE Widevine `MediaDrm` hardware ID** (Space 10's detonation poisoned Space 12); (3) Login/CAPTCHA storms (`27` jobs/`8` CAPTCHAs on Speed; `15` jobs/`6` CAPTCHAs on Timmy) scarred `bdturing`; (4) Active cellular radio without US SIM leaked Indonesia MCC `510`. **No warmup schedule can rescue a flagged `tun0` VPN Space.** |
| **Timmy YT (`1,100`), Timmy IG (`123–164`), Speed YT (`249`)** in Spaces `10/12` | **Working / Healthy** | YouTube and Instagram do **not** apply TikTok's automatic 0-view kill switch to local `tun0` when the exit IP is a clean static US residential IP. Timmy IG also survived because `22` split laptop warmup sessions on a fixed NY IP cleared Meta's probation gate. |
| **vtubers IG** (`baseline_instagram_3day.json`) | **Checkpoint** | `baseline_instagram_3day.json` fires **`68–118 writes/hr`** on Day 1 (`8–10` follows + `15–20` likes + `15–20` saves + `5–7` comments + `profile_setup` in one 30–40m burst) — **5x–8x over** Meta's fresh-account safe cap (`10–15 writes/hr`) and a textbook Video Selfie Checkpoint trigger. |
| **Speed IG** | **0 views** | Mid-warmup IP city-hopping (`VA -> NY -> VA`), IP collision with `vtubers` Space 11, 1-day watch-only warmup, and 5 consecutive posts pushed into an active 0-view filter. |
| **Loud Lobby YT** (Data API v3, `2/day`) | `1,117–1,392` on #1–#6 -> **dead (`0–14`) for 6 weeks** | Standard ~1k Explore test batch on #1–#6, followed by permanent **API-Burst Spam Lock** (`Google Issue Tracker 573208191`: Data API Shorts face stricter reputation floors; `2/day` on a zero-history channel tripped spam lock permanently). |
| **G2G & Timmy YT** (Desktop Studio -> 14d rest -> Mobile App `<=1/day`) | `0–3` -> **recovered to `106–1,180`** | Reversible velocity/desktop friction (not an API burst lock). **~14 days rest** expired the throttle, and switching to **Mobile App at `<=1/day`** moved uploads into Google's highest-trust pipeline. |

---

## 2. Forensic Audit of Your Current `ClipMaker` Warmup Presets

### 2.1 `baseline_instagram_3day.json` — Verdict: **CRITICAL / ACTIVELY HARMFUL (Replace Immediately)**

| Setting in Current Preset | Current Value | Cross-Community Safe Consensus (CN/RU/EN) | Severity | Required Fix |
| :--- | :--- | :--- | :---: | :--- |
| **Day 1 `profile_setup`** | `true` (avatar + bio bundled with heavy writes) | **0 profile edits on Day 1**; stagger **1 field/day** starting Day 2–3; never change username on aged accounts | **CRITICAL** | Remove from Day 1. Avatar Day 2, Bio (no links) Day 3–4. |
| **Day 1 Comments** | `5–7` in 30–40 min (`8–14/hr`) | **0 comments Days 1–2** (RU: Days 1–4); mature cap is only `2–3/hr` | **CRITICAL** | Set `0` on Days 1–2, `0–1` Day 3, `1–2` Days 4–5. |
| **Day 1 Follows** | `8–10` in 30–40 min (`12–20/hr`) | **0 follows Day 1**; `0–2` Day 2; `2–4` Day 3 | **CRITICAL** | Set `0` Day 1; ramp slowly Days 2–5. |
| **Day 1 Saves vs Likes** | `15–20` saves + `15–20` likes (**~100% save:like!**) | **0 saves Day 1**; keep **`saves <= 0.35 * likes`** (after >=70% watch) | **CRITICAL** | Enforce `saves <= floor(likes * 0.35)` hard cap. |
| **Session Structure & Velocity** | Single 30–40m block = **`68–118 writes/hr`** | **2–3 short sessions/day (10–15m, >=3h gap)**; **`<= 10–15 writes/hr`** | **CRITICAL** | Split sessions + enforce `<= 15 writes/session` Days 1–7. |
| **Ramp Direction** | Inverted (`~50` Day 1 -> `~50` Day 2 -> `~10` Day 3 -> Post Day 3) | Monotonic ramp UP (`0 -> 5 -> 12 -> 20`); Story Day 4–5; **First Reel Day 6 (MVP) / Day 10 (Gold)** | **HIGH** | Replace with monotonic 6-Day MVP or 10-Day Gold schedule. |

### 2.2 `baseline_tiktok_4day.json` — Verdict: **TOO HOT ON DAY 1 & MISSING HEALTH GATES**

- **Keep:** No bio link during warmup; `0` comments Days 1–2; niche search + saves; evening EST posting window (`18:00–22:00`); `<=1` post/day Weeks 1–2.
- **Fix Immediately:**
  1. **Zero Day 1 cool-in (`静置` / `отлежка`):** `30–40m + 15–20 likes + 3–5 follows + profile_setup` in one Day 1 block is too hot -> drop Day 1 to **10–15m passive cool-in (`0–4 likes, 0–1 follow, 0 profile setup`)**.
  2. **Unsplit marathon block:** Split every day into **2–3 sessions (10–15m each, >=3–4h gap)** inside US waking hours.
  3. **Profile setup timing:** Move one-shot setup (avatar + name + bio, NO link) to **Day 2 (Lean 5-Day)** or **Day 3 (Safe 7-Day)**, then **freeze profile edits for 14 days**.
  4. **Missing Pre-Post Gates & Post-Publish Dwell:** Add **Like-Stick Check (`点赞留存测试`)**, **FYP >=60% niche saturation gate**, **Account Check**, **10–15m pre-post browse + 10–15m post-publish stay-on-app**, and **24h no-delete rule**.
  5. **First post day:** Shift from Day 3 to **Day 4 (Lean 5-Day)** or **Day 6 (Safe 7-Day for automated Android)**.

### 2.3 `baseline_youtube_3day.json` & Early Posting Ramp — Verdict: **CRITICAL GOOGLE 3D RISK ENGINE & RAMP VIOLATIONS**

- **Keep:** Long-form (`3–5+ min`) + niche Shorts watch mix (half search, half home) — just lighten Day 1 to `10–15m` passive.
- **Fix Immediately:**
  1. **Day 1 `profile_setup: true` burst** (avatar + banner + description + US country on Day 1) hits Google's **first 24–48h bot-flag window** -> stagger across **Days 4–6** (Day 4 channel+avatar, Day 5 banner+US, Day 6 description with zero links).
  2. **Day 1–3 comments (`3–7`) + likes (`15–24`) + subs (`5–10`):** 3x–5x above fresh-account farming caps -> **Day 1: 0 likes, 0 subs, 0 comments**; **NO comments before Day 5**.
  3. **Zero Google ecosystem warming:** Fresh Google accounts (`новореги`/`新号`) need **5–7 days** including **Google Search (3–5/day), Google Maps (1–2 US lookups/day), and Gmail (1–2 reads/day)** to pass Google's 3D Risk Engine (2–3 days is only safe for **30+ day aged Gmails**).
  4. **Dangerous Week 2–3 pace (`2/day` Week 2 -> `3/day` Week 3):** Triggers feed cannibalization (`互相抢流量`) and spam locks on `<30-day` channels -> **Week 1: every 48h (max 1/day)**; **Week 2–3: strictly 1/day**; **Week 4+: max 2/day (`>=8–12h` apart)** only if healthy; **NEVER 3/day on a young channel** (scale horizontally across channels instead).
  5. **Upload pipeline:** Hard-pin **Mobile App** for Month 1; **ban Data API v3 on `<30-day` channels** without Advanced Features.

---

## 3. Consensus-Backed Warmup Recipes (2024–2026)

### 3.1 TikTok — Safe 7-Day (Automated Phones) & Lean 5-Day (Clean Native)

**Russian UBT nuance (`Отлежка` vs `Прогрев`):** Russian arbitrageurs split into *Burner* (`20–40m` feed training + `3–5` native in-app drafts + `12–24h` rest) vs *Long-Term Brands* (`3–7 days` structured warming). Because Queen Hora builds durable brands on limited hardware, use **Safe 7-Day** for automated Android runs and **Lean 5-Day** only on spotless clean setups.

| Day | Lean 5-Day (`tiktok_lean_5day`) | Safe 7-Day (`tiktok_safe_7day` — Recommended for RobotApp) |
| :---: | :--- | :--- |
| **Day 1** | **Cool-in:** 2x 6–9m (`12–18m` total), `2–4` likes, `0–1` follow, `0–1` save, `0` comments, `0` profile edits. Wait >=4–6h post-signup. | **True `静置`/`отлежка`:** 1x `5–10m`, `0–2` likes, `0` follows, `0` saves, `0` comments, `0` searches, `0` profile edits. |
| **Day 2** | **Seed + Profile:** 2x (`20–30m`), `5–8` likes, `1–2` follows, `1–2` saves, `0` comments, `1–2` niche searches. **One-shot profile setup** in session 2 (avatar+name+bio, NO link) -> freeze 14d. | **Niche Seeding:** 2x (`20–25m`), `3–5` likes, `1–2` follows, `1–2` saves, `0` comments, `1–2` niche searches (`65–75%` full niche watch / `1.5–4.5s` quick-skip off-niche). |
| **Day 3** | **Deep Warm + Gate:** 3x (`25–35m`), `7–10` likes, `1–3` follows, `2–3` saves, `1–2` unique comments, `0–1` copy-link share. **Gate: Like-Stick Check.** | **Profile Setup + Tagging:** 2x (`25–35m`), `5–8` likes, `1–2` follows, `1–2` saves, `0–1` comment, `1–2` searches. **One-shot profile setup** (no link) -> freeze 14d. |
| **Day 4** | **First Post (Evening EST `18:00–22:00`):** 2x (`20–30m`), `5–8` likes. **Gates: Like-Stick + FYP >=60% niche + Account Check.** Pre-browse `10–15m` -> **Post #1** -> **stay on app `10–15m`**. | **Deep Human Signals:** 3x (`30–40m`), `6–10` likes, `1–3` follows, `2–3` saves, `1–2` comments, `1` copy-link share, `2–5m` niche LIVE dwell. **Gate: Like-Stick Check.** |
| **Day 5** | **Maintain & Audit:** Check Post #1 24h views (`>=200` healthy; `0–10` = stop & audit IP/device). Keep `<=1` post/day + `15–20m` browse through Day 14. | **Pre-Launch Check + Draft:** 2x (`20–30m`), `6–9` likes, `1–2` follows, `1–2` saves, `1–2` comments. **Gates: Like-Stick + FYP >=60% + Account Check.** Optional: save clip #1 to Drafts. |
| **Day 6** | Steady `<=1` post/day (`18:00–22:00` EST) + Upload Sandwich (`10–15m` pre/post browse). | **First Post (Evening EST):** 2x (`20–25m`), `5–8` likes. **Gates pass** -> Pre-browse `10–15m` -> **Post #1** -> **stay on app `10–15m`**. Never delete inside 24h! |
| **Day 7+** | Steady `<=1` post/day through Day 14. | **Audit & Cadence:** Check Post #1 24h views (`>=200` healthy). Post #2 evening EST + Upload Sandwich. Keep `<=1` post/day through Day 14. |

**TikTok Myths Debunked (`养号智商税`):** Skip 2-hour LIVE hanging, `互关互赞` mutual-like pods (actively harmful!), copy-pasting viral comments, and blaming "insufficient warmup" for `200–300` views (200–500 proves anti-fraud passed; above 500 is 3-second hook + retention!).

*(Exact drop-in JSON files `tiktok_lean_5day.json` and `tiktok_safe_7day.json` are preserved verbatim in `data/research_notes/11_warmup_tiktok_cn_en.md` lines 141–444.)*

---

### 3.2 Instagram Reels — 6-Day MVP & 10-Day Gold Standard

**Hard Guardrails (Enforce in Code):** Max `10–15` total writes/session Days 1–7; `saves <= floor(likes * 0.35)` only after `>=70%` watch; **0 bio links until Day 14+**; **1 profile edit/day max**; mandatory `12–24h` settle after fresh login (`48–72h` on bought/aged login); forced `48h` write-pause if IP ever changes; `3-Reel 0-view` circuit breaker -> `72h` freeze + 5s native camera diagnostic clip.

| Day | Track A: 6-Day MVP (`instagram_mvp_6day`) | Track B: 10-Day Gold Standard (`instagram_safe_10day`) |
| :---: | :--- | :--- |
| **Day 1** | 2x `10–12m`, `0–2` likes, `0` saves, `0` follows, `0` comments, **0 profile edits**. | Pure `отлежка` / passive browse: 2x `10m`, **0 writes**, **0 profile edits**. |
| **Day 2** | 2x `10–15m`, `3–6` likes, `0–1` save, `0–2` follows, `0` comments, **Avatar ONLY**. | 2x `10–15m`, `2–5` likes, `0` saves, `0` follows, `0` comments, 0 edits. |
| **Day 3** | 2x `12–15m`, `6–10` likes, `1–2` saves, `2–4` follows, `0–1` comment, **Bio ONLY (no link)**. | 2x `12–15m`, `4–8` likes, `1` save, `1–2` follows, `0` comments, **Avatar ONLY**. |
| **Day 4** | 2–3x `10–15m`, `8–14` likes, `2–3` saves, `3–5` follows, `1–2` comments, **1 casual Story** + optional Creator switch. | 2x `12–15m`, `6–10` likes, `1–2` saves, `2–3` follows, `0` comments, **Bio ONLY (no link)**. |
| **Day 5** | 2–3x `10–15m`, `10–16` likes, `2–4` saves, `3–6` follows, `1–2` comments; verify Story views indexed. | 2–3x `12–15m`, `8–12` likes, `2` saves, `2–4` follows, `0–1` comment, **1 casual Story**. |
| **Day 6** | 2x `12–15m`, **POST FIRST REEL**, stay browsing **`10–15 min` AFTER posting**. | 2–3x `12–15m`, `8–14` likes, `2–3` saves, `3–5` follows, `1–2` comments, Creator switch. |
| **Days 7–10** | Steady `1` Reel every `24–48h` (Week 1) -> `1/day` (Week 2). Never batch-delete 0-view Reels. | **Day 7:** Light rest day. **Day 8:** 1 static photo post. **Day 9:** Light browse. **Day 10:** **POST FIRST REEL** + `10–15m` post-browse -> Day 11 rest -> Day 12 Reel #2 -> Day 14 Reel #3 (`1/day`). |

---

### 3.3 YouTube Shorts — 7-Day Google Ecosystem Warmup + Week 1–4 Posting Ramp

*(If Gmail is already `30+ days` aged with real history, compress Days 1–3 into Days 1–2. For fresh Google accounts, run all 7 days.)*

| Day | Google Ecosystem (3D Risk Engine) | YouTube Watch Mix | Likes / Subs / Comments | Channel Setup & Verification | Uploads |
| :---: | :--- | :--- | :---: | :--- | :---: |
| **Day 1** | Open Gmail (read mail), `3–5` Google Searches, `1–2` Google Maps US lookups. | `10–15m` passive (2 long-form `3–5m+`). | **`0 / 0 / 0`** | **NONE** (24–48h high-risk window). | `0` |
| **Day 2** | `3–5` Searches + click 2 sites, `1` Maps route, Gmail newsletter read. | `20–25m` (2–3 niche long-form + `10m` niche Shorts). | `0–1 / 0 / 0` | **NONE.** | `0` |
| **Day 3** | `3–5` Searches, `1` Maps star/bookmark, check Gmail. | `25–30m` (half Search/long-form, half Shorts feed). | `1–2 / 0–1 / 0` | **NONE.** | `0` |
| **Day 4** | `3–5` Searches, Gmail check (optional recovery email). | `25–35m` (2 long-form + `15–20m` niche Shorts). | `1–3 / 1 / 0` | **Create channel + Avatar ONLY.** | `0` |
| **Day 5** | `3–5` Searches, `1` Maps lookup. | `25–35m` (1–2 long-form + `20m` Shorts + 1 Watch Later). | `2–3 / 1–2 / 0–1` | **Banner + Country = US.** Optional SMS verify (**Intermediate Features**). | `0` |
| **Day 6** | `3–5` Searches, Gmail check. | `25–35m` (verify **>=70% / ~8 of 12** feed recs match niche). | `2–4 / 1–2 / 1` | **Channel Description (ZERO external links).** *(If doing Video/ID verify for Advanced Features, do here & wait `48–72h`!)* | `0` |
| **Day 7** | Light Gmail/Search check. | `20–30m` warm session around upload. | `2–3 / 0–1 / 0–1` | `1080x1920`, H.264/AAC, `15–45s`, Not Made for Kids, 1–3 tags. | **Short #1 (Mobile App ONLY)** |

**Post-Warmup Posting Ramp (Hard Ceilings):**
- **Posting Week 1 (Age 7–13d):** `3–4` Shorts/week (**1 every 48h**, hard max `1/day`), **Mobile App ONLY**, `>=24–48h` spacing.
- **Posting Week 2 (Age 14–20d):** **`1` Short/day max**, **Mobile App ONLY**, `>=20–24h` spacing.
- **Posting Week 3 (Age 21–27d):** **`1` Short/day steady** (do NOT jump to `2–3/day` yet!).
- **Posting Week 4+ (Age 28–30+d & Advanced Features Enabled):** Stay `1/day` or step to **`max 2/day` (`>=8–12h` apart, NEVER `<6h`)**; eligible for Desktop/API graduation (see `docs/research/desktop-vs-phone-hybrid-2026.md`). **NEVER `3/day` on a young single channel.**

---

## 4. IP Hygiene, Login Safety & Recovery Rules (`4 Days` vs `14 Days`)

### 4.1 Five Non-Negotiable Infrastructure & Operational Rules
1. **Kill On-Device Android `VpnService` (`tun0`) & Wi-Fi Manual HTTP Proxy (`Is-Mockip: 1`) for TikTok:** Both are explicitly detected by TikTok's `VPNInterceptor.java` and `libmetasec_ov.so`. Move routing upstream to an OpenWrt router (`PassWall2` Multi-SSID / MAC ACL) so Android sees native `TRANSPORT_WIFI` with zero VPN apps installed.
2. **1 Brand : 1 Static Residential/ISP (or 4G Mobile) IP — Zero Auto-Rebuild City Hopping:** Never hop cities (`VA -> NY -> VA`) or share a polluted IP across brands (`Speed` + `vtubers`). Hard-fail a sitting rather than falling back to a mismatched proxy node.
3. **Hard Cap Physical Device Accounts & Isolate Owner Profile for TikTok:** Android Multi-User Spaces (`10/11/12`) share the **same global TEE Widevine `MediaDrm` ID**. Keep **max 2–3 TikTok accounts** (ideal: 1 flagship in User 0) and **3–4 IG accounts** per physical Android phone.
4. **Radio & Locale Hygiene (Indonesia -> US):** **Airplane Mode ON -> Wi-Fi ON** (stops baseband scanning Indonesia MCC `510` towers), Location Services OFF, Wi-Fi/BT scanning OFF, English (US) only (delete non-EN keyboards), `time_12_24=12`, manual US timezone matching proxy city (stop secondary Spaces with `am stop-user -f` before any TZ switch!), optional dead/unactivated US SIM (`废卡`, MCC `310/311`).
5. **Zero Automated Login / CAPTCHA Loops:** Cap login retries at **1**; halt immediately on CAPTCHA/logout for human review (already landed in RobotApp `a6ec8d9`).

### 4.2 Tiered Recovery Policy (Replacing the Flat 4-Day Rule)

**Honest Verdict on the 4-Day Rest Rule:** **4 days is ONLY enough for Tier 1 soft throttles on an already clean environment.** For Tier 2 hard flags (IP hopping, CAPTCHA/login storms, proxy/Space shadowbans, upload bursts), all three communities converge on **10–14 days** — matching Queen Hora's real `14–17d` recoveries on `G2G` and `Timmy YT`!

| Tier & Cause | Rest Duration | Exact Protocol (Mandatory Phase 0 First!) | Abandon / Kill Switch |
| :--- | :---: | :--- | :--- |
| **Tier 1: Soft Rate-Limit** (fast post, minor hiccup on a verified clean device & static IP) | **3–5 days** (4 days OK) | `48–72h` silence -> resume `<=1/day` with fresh original video. **Never delete 0-view clips inside 24–48h.** | If 2nd/3rd clean post still `0–5` views -> escalate to Tier 2. |
| **Tier 2: Hard Security / Environment Flag** (IP city-hop, login/CAPTCHA storm, `tun0` VPN/Space flag, YT burst) | **14 days** | **Phase 0 (BEFORE clock starts):** Fix network/Space/IP permanently (resting inside a broken VPN Space resets nothing!).<br>**Days 1–7:** Strict radio silence (zero posts, zero logins, zero likes, do not open app).<br>**Days 8–14:** Light human re-warm (`15–20m/day`, `3–5` likes, ZERO posts; YT Shorts can stay dormant).<br>**Day 15:** Post 1 fresh original clip (native camera/Duet on TT) and wait `24h`. | If **2–3 clean test posts spaced 48h apart** still hit `0–5` views (`0% For You` / `0 Shown in Feed`) on a verified clean setup -> **abandon account** (`Loud Lobby` at 6 weeks = retire!). If a brand-new account on the same phone also gets 0 views -> **Widevine hardware ID is burned for TikTok**. |
