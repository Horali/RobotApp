# Complete Warmup (`养号` / `прогрев`), IP Hygiene & Shadowban Recovery Guide (2024–2026)

*All 5 Warmup & Anti-Fraud Research Tracks (`W1–W5`, ~115 primary-source queries across Chinese, Russian, and English communities + direct audit of Queen Hora's `ClipMaker` presets and batch results) combined into one complete, self-contained handbook.*

## Table of Contents
1. [Forensic Diagnosis of Your Real Test Batch](#1-forensic-diagnosis-of-your-real-test-batch)
2. [Line-by-Line Audit of Your Current `ClipMaker` Warmup Presets](#2-line-by-line-audit-of-your-current-clipmaker-warmup-presets)
3. [TikTok Complete Warmup Guide (Lean 5-Day & Safe 7-Day + JSONs + Myths)](#3-tiktok-complete-warmup-guide-lean-5-day--safe-7-day--jsons--myths)
4. [Instagram Reels Complete Warmup Guide (6-Day MVP & 12–14 Day Gold + Guardrails)](#4-instagram-reels-complete-warmup-guide-6-day-mvp--1214-day-gold--guardrails)
5. [YouTube Shorts Complete Warmup & Week 1–4 Posting Ramp Guide](#5-youtube-shorts-complete-warmup--week-14-posting-ramp-guide)
6. [Russian & CIS UBT (`УБТ`) Field Playbook & Cross-Device Migration](#6-russian--cis-ubt-убт-field-playbook--cross-device-migration)
7. [IP Switching, Android `VpnService` (`Use-Vpn: 1`), CAPTCHA Storms & `4d vs 14d` Recovery](#7-ip-switching-android-vpnservice-use-vpn-1-captcha-storms--4d-vs-14d-recovery)
8. [Primary Sources Consulted (CN / RU / EN)](#8-primary-sources-consulted-cn--ru--en)

---

## 1. Forensic Diagnosis of Your Real Test Batch

Your real test batch (`G2G`, `Timmy`, `Speed`, `vtubers`, `Loud Lobby`) acted like a controlled lab experiment. Every single view count maps directly to documented 2024–2026 anti-fraud rules across Chinese, Russian, and English operator communities:

| Account & Setup | Observed Result | Exact Root Cause |
| :--- | :--- | :--- |
| **G2G TikTok** (User 0, NO VPN app, automated) | **`74–91` views** (manual Samsung: `134–159`) | **Clean environment, mild cold-start drag.** Running in native Owner profile (`/data/user/0`) with zero `tun0` VPN cleared TikTok's hard anti-fraud gate. The gap below the standard `200–500` initial seed pool comes from early behavioral drag and first-3-second hook retention, not a hard ban. |
| **Timmy TikTok** (Space 12, Android `sing-box` VPN, static NY IP, no SIM, `15` login jobs / `6` CAPTCHAs) | **`0, 0, 0, 1, 0, 0`** on 6/6 robot posts (manual Samsung Timmy got **`140, 134`**!) | **TikTok-exclusive 4-layer stack kill — NOT a dead account and NOT warmup!** Manual Samsung proved Timmy itself was alive. Space 12 killed it through: (1) Android `VpnService` (`tun0` + `TRANSPORT_VPN` -> `Use-Vpn: 1` header + `libmetasec_ov.so`), (2) secondary user `/data/user/12` sharing the **same global TEE Widevine `MediaDrm` hardware ID** poisoned by Speed in Space 10, (3) `15` login jobs / `6` CAPTCHAs scarring `bdturing`, and (4) active cellular radio without a US SIM leaking Indonesia MCC `510`. |
| **Speed TikTok & IG** (Space 10, warmed VA -> NY -> rebuilt VA shared with `vtubers` Space 11 + `27` login jobs / `8` CAPTCHAs) | **`0` views on TT & IG** (YT still got `249`) | **Triple cascade:** (1) rapid city-hopping (`VA -> NY -> VA`), (2) IP collision sharing Virginia IP with Space 11 (`vtubers`), and (3) massive login/CAPTCHA storm tripping TikTok `bdturing` + Instagram `challenge_required` / reach lock. On IG, posting 5 Reels after 1 day watch-only + IP switch buried it deeper into the 0-view filter. |
| **Timmy YT (`1,100`) & Timmy IG (`123–164`)** inside Space 12 (same VPN app!) | **Healthy / Working** | YouTube and Instagram do **not** apply TikTok's automatic 0-view kill switch to local `tun0` when the exit IP is a clean static US residential IP. Timmy IG also survived because **22 split sessions** on a fixed NY IP satisfied Meta's probation gate (`123–164` views = healthy non-follower test pool). |
| **vtubers IG** (`baseline_instagram_3day.json`) | **Hit Checkpoint** | `baseline_instagram_3day.json` fired **`68–118 writes/hr`** on Day 1 (`profile_setup` + `8–10` follows + `5–7` comments + `15–20` likes + `15–20` saves in 30–40 min) — the #1 textbook trigger for Meta's 3D Video Selfie Checkpoint. |
| **Loud Lobby YT** (brand-new channel, YouTube Data API v3, `2/day` burst) | `1,117–1,392` on Shorts #1–#6 -> **dead (`0–14`) for 6 weeks** | Shorts #1–#6 hit YouTube's standard ~1k Explore test batch and stopped there. **Google Issue Tracker `573208191`** confirms Data API Shorts face stricter reputation floors; bursting `2/day` via API on a zero-history channel triggered a permanent channel-level spam lock (`0 Shown in Feed`). |
| **G2G & Timmy YT** (Desktop Studio -> ~14d rest -> Mobile App `<=1/day`) | `0–3` -> **recovered to `106–1,180`** | Reversible velocity/desktop friction (G2G double-posted 3 min apart; both used young-channel laptop Studio without an API burst lock). Resting **~14 days** cleared the throttle, and moving to **Mobile App at `<=1/day`** unlocked Google's highest-trust native pipeline. |

---

## 2. Line-by-Line Audit of Your Current `ClipMaker` Warmup Presets

### 2.1 `baseline_instagram_3day.json` — Verdict: **CRITICAL / ACTIVELY HARMFUL**

This preset behaves like an aggressive TikTok burst script bolted onto Instagram. It breaks **seven independent Meta anti-spam rules on Day 1** and uses an **inverted ramp** (heaviest on Days 1–2, quiet on Day 3, then posting too early on Day 3):

| Current Setting | Severity | Why It Breaks Instagram (CN / RU / EN Evidence) | Required Fix |
| :--- | :---: | :--- | :--- |
| **Day 1 `profile_setup: true`** (avatar + bio + active writes) | **FATAL** | Stacking avatar + bio edits on Day 1 next to outbound write bursts is the #1 Video Selfie Checkpoint trigger (`vtubers IG`). | **0 profile edits on Day 1.** Stagger 1 field/day (Avatar Day 2, Bio Day 3–4; never change username on aged accounts). |
| **Day 1 `5–7` comments** in 30–40 min (`8–14/hr`) | **FATAL** | Comments are Meta's #1 most scrutinized write action. Even mature accounts cap at `2–3` comments/hr; warmup consensus is **`0` comments Days 1–2** (RU: Days 1–4). | **`0` comments Days 1–2**, `0–1` Day 3, `1–2` Days 4–5 (max `1`/session). |
| **Day 1 `8–10` follows** in 30–40 min (`12–20/hr`) | **FATAL** | CN, RU, and EN communities all require **`0` follows on Day 1**. `12–20/hr` hits the mature-account ceiling on a zero-trust probation account. | **`0` follows Day 1**, `0–2` Day 2, `2–4` Day 3. |
| **Day 1–2 `15–20` saves + `15–20` likes** (`~100%` save-on-like) | **HIGH RISK** | Real humans average `20–30%` likes and `10–20%` saves per 10 Reels (**saves = `25–40%` of likes**). Saving nearly every liked video is a deterministic bot signature. | **`0` saves Day 1**; hard-lock **`saves <= floor(likes * 0.35)`**, only after `>=70%` watch completion. |
| **Single 30–40 min dump** (`45–59` writes = **`68–118/hr`**) | **FATAL** | Safe warming velocity is **`<= 10–15` total writes/hr** split into **2–3 short `10–15` min sessions** (`>=3h` apart). Current preset runs `5x–8x` over the ceiling. | Split into `2–3` short sessions (`>=3h` gap); cap `<= 10–15` writes/session Days 1–7. |
| **Identical Day 1 & Day 2 bounds + Day 2 Story** | **HIGH RISK** | Flat identical numeric ranges across days look scripted; posting a Story on Day 2 is 48h too early. | Vary daily bounds monotonically; first Story **Day 4–5**. |
| **Day 3 drop to 10 actions -> immediate Reel #1** | **HIGH RISK** | Inverted ramp (`50 -> 50 -> 10`) instead of ramping UP (`0 -> 5 -> 12 -> 20`). Day 3 is too early for real Reels reach. | Ramp monotonically; post **Reel #1 on Day 6 (MVP)** or **Day 10 (Gold Standard)**. |
| **Days 4–7 single `/night` light warmup** | **SUBOPTIMAL** | Rigid single daily timestamp looks automated. | Split into `2` jittered windows (`+/-30–90m`) + mandatory `10–15m` post-upload browse. |

### 2.2 `baseline_tiktok_4day.json` — Verdict: **GOOD FOUNDATION, TOO HOT ON DAY 1 & MISSING GATES**

- **Keep:** No bio link during warmup; `0` comments Days 1–2 (`1–2` Day 3); combining FYP + niche search + saves; `2–3` off-niche clips for light variance; evening EST post window (`18:00–22:00`); `<= 1` post/day Weeks 1–2.
- **Fix:**
  1. **No Day 1 cool-in (`静置`/`отлежка`):** `30–40m + 15–20 likes + 3–5 follows + profile_setup` on Day 1 triggers bot classifiers -> drop Day 1 to `5–15m`, `0–4` likes, `0–1` follow, `0` profile edits.
  2. **Unsplit marathon session:** Split into **2–3 short sessions (`10–15m`, `>=3–4h` gap)** in US waking hours.
  3. **Day 1 `profile_setup: true`:** Move to one-shot setup on **Day 2 (Lean)** or **Day 3 (Safe)**, then **freeze edits for `14` days**.
  4. **Day 3 first post is tight for automated Android:** Shift to **Day 4 (Lean 5-Day)** or **Day 6 (Safe 7-Day)**.
  5. **Missing Health Gates & Post-Publish Dwell:** Add **Like-Stick Check (`点赞留存测试`)**, **FYP `>=60%` niche gate**, **Account Check**, `10–15m` pre-post browse, `10–15m` post-publish stay-on-app, and `24h` no-delete rule.

### 2.3 `baseline_youtube_3day.json` & Early Posting Pace — Verdict: **CRITICAL GOOGLE RISK ENGINE & RAMP BUGS**

| Parameter | Current Config | Cross-Community Consensus (RU / CN / EN) | Severity | Required Fix |
| :--- | :--- | :--- | :---: | :--- |
| **Warmup Length** | `3` days | **`5–7` days min** for fresh Google accounts (`7–14d` high trust); `2–3d` works *only* on `30+` day aged Gmails | **HIGH** | Extend to **`7` days** for fresh Google accounts (compress to 3–4d only for `30d+` aged Gmails). |
| **Day 1 `profile_setup: true`** | Avatar + banner + desc + US all Day 1 | **Days `4–6` staggered** (1 change/day); first 24–48h is #1 Google 3D Risk Engine bot flag | **CRITICAL** | Remove Day 1 setup. Day 4 channel+avatar, Day 5 banner+US, Day 6 description (zero links). |
| **Day 1–3 Comments / Likes / Subs** | `3–7` comments, `15–24` likes, `5–10` subs in 72h | **Day 1: `0/0/0`**; **`0` comments Days 1–4**; Day 2–3: `0–2` likes, `0–1` sub | **CRITICAL** | Slash Day 1–3 writes by ~80%; **no comments before Day 5**. |
| **Google Ecosystem Activity** | None (YouTube-only) | Daily **Google Search (`3–5`) + Google Maps (`1–2` US spots) + Gmail (`1–2`)** | **HIGH** | Add light Search/Maps/Gmail steps to pass Google's 3D Risk Engine. |
| **Watch Mix** | `30–45m/day` (long-form + Shorts, Search + Home) | Good concept; just ease Day 1 to `10–15m` passive, Days 2–7 `20–35m` | **GOOD** | Keep the long-form + niche Shorts mix! |
| **Upload Method** | Unpinned (used Data API & laptop Studio early) | **Mobile App strictly** for Month 1; ban Data API on `<30d` channels | **CRITICAL** | Hard-pin **Mobile App** Weeks 1–4. |
| **Week 1 -> 2 -> 3 Pace** | `1/day` -> **`2/day`** -> **`3/day`** | Week 1: **every `48h` (max `1/day`)**; Week 2–3: **`1/day` steady**; Week 4+: **max `2/day` (`>=8–12h` apart)**; **NEVER `3/day`** on a young channel | **CRITICAL** | Cap Month 1 at `1/day` (Weeks 1–3) and max `2/day` (Week 4+ if healthy). Scale horizontally across channels instead. |

---

## 3. TikTok Complete Warmup Guide (Lean 5-Day & Safe 7-Day + JSONs + Myths)

### 3.1 Core 2024–2026 Anti-Fraud Mechanics & Daily Limits
- **Day 0 posting fails ~90% of the time** on fresh cross-border setups. Always observe a **Day 1 cool-in (`静置`/`отлежка`)** before heavy actions.
- **Session Splits (`三进三出`):** Split daily time into **2–3 short sessions (`10–15` min each, `>=3–4h` apart)** during target-country waking hours (`08:30–11:00`, `13:00–16:30`, `18:30–22:30` EST). Unbroken 40-minute marathons look robotic.
- **Watch vs. Quick-Skip Ratio:** Full-watch (`100%`, plus `15–25%` chance of `1.2–2x` rewatch loop) on **`60–70%`** of niche clips; quick-skip (`1.5–4.5s`) on **`30–40%`** off-niche clips. Never use fixed dwell timers — use variable Gaussian/bimodal distributions and curved human swipes (`mtk-tpd` `/dev/uinput`).
- **Safe Action Ceilings (New Accounts):**

| Action | Healthy Ratio | Safe Day 1 | Safe Days 2–4 | Hard Risk Trigger |
| :--- | :--- | :---: | :---: | :--- |
| **Watch Time** | `60–70%` full niche / `30–40%` quick-skip | `5–15` min (`1–2` mini sessions) | `20–40` min/day (`2–3` sessions) | Unbroken `40+` min marathon on Day 1 |
| **Likes (`点赞`)** | `10–15%` of watched clips (after `>=75%` watch) | `0–4` | `5–12`/day (`3–5`/session) | `>1` like/min or liking without watching |
| **Follows (`关注`)** | `1–3%` (1 per 30–50 niche clips) | `0–1` | `1–3`/day (never back-to-back) | Burst follows -> `"You are following too fast"` |
| **Saves (`收藏`)** | `5–8%` (high trust weight in 2025–2026) | `0–1` | `1–3`/day | Spamming saves on unrelated clips |
| **Comments (`评论`)** | `2–5%` (short, unique, typed naturally) | **`0`** | Day 2: `0–1`; Day 3+: `1–2`/day | Emoji-only, copy-paste, instant paste |
| **Niche Searches** | `1–2` terms/day (watch top `3–5` fully) | `0–1` | `1–2`/day | Searching `10+` terms rapidly |
| **Shares (`复制链接`)** | Occasional copy-link action | `0` | Day 3+: `0–1`/day | Mass sharing |

### 3.2 Mandatory Pre-Post Health Gates & First-Post Protocol
1. **Profile Edit Freeze:** **Zero bio links** until Day `14+`. Edit profile **once** (avatar + display name + niche bio, NO link) on Day 2 (Lean) or Day 3 (Safe), then **freeze all profile edits for `14` days**.
2. **Like-Stick Check (`点赞留存测试`):** On Day 3–4, check your profile's Liked Videos tab `>=15–30` min (or next session) after liking 2–3 clips. **If likes disappeared**, the account/IP is soft-flagged (`Action Blocked`) -> **do NOT post**; rest `24–48h` and audit IP/device first!
3. **FYP Niche Saturation Gate (`推荐页垂直度`):** Check 10–15 consecutive FYP clips. At least **`60–70%`** must match your niche before Post #1 (if not, repeat 1 more warmup day).
4. **Account Check:** Verify `Profile -> Menu -> TikTok Studio -> Account Check` is clean.
5. **Upload Sandwich & 24h No-Delete Rule:**
   - Browse FYP **`10–15` min before upload** -> transfer video cleanly (never through WhatsApp/WeChat compression) -> optionally stage in Drafts -> publish in evening EST (`18:00–22:00`) -> **stay on the app `10–15` min after publish** scrolling FYP normally (never force-close immediately!).
   - **Wait a full `24` hours before judging views** (first posts often sit at `0` for `4–24h` in moderation). **NEVER delete and re-upload inside `24h`**!
   - **24h View Diagnosis:** `200–500` views = healthy (passed anti-fraud; grow via 3s hooks & retention); `70–199` = mild behavioral/hook drag; `0–10` (and Duet test also `0`) = IP/VPN/device burnt.

### 3.3 Real Signals vs. Chinese Myths (`养号智商税 / 玄学`)

| Category | Practice | Verdict |
| :--- | :--- | :--- |
| **REAL** | Clean non-VPN residential/mobile IP (zero `tun0`), aligned timezone/language, GPS off | **#1 determinant** of `0` views vs live distribution. |
| **REAL** | Day 1 cool-in + 3–7d multi-session browsing + Like-Stick + FYP `>=60%` + Upload Sandwich + `24h` no-delete | Prevents bot/spam suppression and verifies account health before Post #1. |
| **NUANCED** | Does watching niche clips give a secret "views multiplier"? | **No secret boost** (Douyin officially clarified this); warmup builds anti-fraud trust and tunes the initial seed audience, while retention drives views past `200–500`. |
| **MYTH** | Mandatory 2-hour LIVE hanging or following official accounts | Course-seller folklore (2–5 min LIVE dwell is optional realism, never required). |
| **MYTH** | Airplane mode toggle / exact `三进三出` ritual fixes a dirty VPN/IP | Useless against flagged ASNs, `tun0`, or banned Widevine IDs. |
| **MYTH** | Mutual follow/like pods (`互关互赞`), buying starter likes, or copy-pasting viral comments (`复制神评`) | **Actively harmful** — poisons audience graph and trips duplicate-text spam filters. |
| **MYTH** | "Stuck at 200–300 views means I didn't warm up long enough" | False! `200–500` views proves anti-fraud passed; fix video hook, pacing, and originality instead. |

### 3.4 Drop-In JSON Presets (Lean 5-Day & Safe 7-Day)

#### Preset A: `tiktok_lean_5day.json` *(Fast Launch on Verified Clean Non-VPN Phones)*
```json
{
  "preset_id": "tiktok_lean_5day",
  "platform": "tiktok",
  "tier": "lean",
  "target_timezone": "America/New_York",
  "active_windows_local": [["08:30", "11:00"], ["13:00", "16:30"], ["18:30", "22:30"]],
  "pre_checks": {
    "require_no_vpn_app_transport": true,
    "require_timezone_language_match": true,
    "require_gps_off": true,
    "require_no_conflicting_sim": true
  },
  "behavior_rules": {
    "niche_full_watch_ratio": [0.65, 0.75],
    "niche_rewatch_probability": 0.2,
    "off_niche_quick_skip_sec": [1.5, 4.5],
    "min_watch_pct_before_like": 0.75,
    "min_gap_between_sessions_hours": 3,
    "profile_edit_freeze_days_after_setup": 14,
    "no_bio_link_until_day": 14,
    "no_delete_video_hours": 24
  },
  "days": [
    {
      "day": 1, "phase": "cool_in", "sessions": 2,
      "watch_minutes_total": [12, 18], "likes": [2, 4], "follows": [0, 1],
      "saves": [0, 1], "comments": [0, 0], "shares_copy_link": [0, 0],
      "niche_searches": [0, 1], "off_niche_videos": [2, 3],
      "profile_setup": false, "gates": [], "post": false,
      "notes": "Wait >=4-6h post-signup (24h ideal). Passive FYP + max 1 light niche search."
    },
    {
      "day": 2, "phase": "niche_seeding_and_profile", "sessions": 2,
      "watch_minutes_total": [20, 30], "likes": [5, 8], "follows": [1, 2],
      "saves": [1, 2], "comments": [0, 0], "shares_copy_link": [0, 0],
      "niche_searches": [1, 2], "off_niche_videos": [2, 3],
      "profile_setup": {"enabled": true, "fields": ["avatar", "display_name", "bio_no_link"], "one_shot_then_freeze": true},
      "gates": [], "post": false,
      "notes": "Search 1-2 niche keywords, full-watch 3-5 top clips. One-shot profile setup in session 2; no bio link."
    },
    {
      "day": 3, "phase": "deep_warmup_and_health_check", "sessions": 3,
      "watch_minutes_total": [25, 35], "likes": [7, 10], "follows": [1, 3],
      "saves": [2, 3], "comments": [1, 2], "shares_copy_link": [0, 1],
      "niche_searches": [1, 2], "off_niche_videos": [1, 2],
      "profile_setup": false, "gates": ["like_stick_check"], "post": false,
      "notes": "Verify Day 2 likes stuck. Add 1-2 short unique niche comments. Optional: save clip #1 to Drafts."
    },
    {
      "day": 4, "phase": "first_post_launch", "sessions": 2,
      "watch_minutes_total": [20, 30], "likes": [5, 8], "follows": [0, 2],
      "saves": [1, 2], "comments": [1, 2], "shares_copy_link": [0, 1],
      "niche_searches": [0, 1], "off_niche_videos": [1, 2],
      "profile_setup": false,
      "gates": ["like_stick_check", "fyp_niche_min_60pct", "account_check_clean"],
      "post": {
        "enabled": true, "count": 1, "window_local": ["18:00", "22:00"],
        "pre_post_browse_minutes": [10, 15], "post_publish_stay_on_app_minutes": [10, 15],
        "fallback_if_gate_fails": "repeat_day_3_and_post_day_5"
      },
      "notes": "Post only if gates pass. Browse 10-15m before & stay 10-15m after. Wait 24h before judging."
    },
    {
      "day": 5, "phase": "post_launch_maintenance", "sessions": 2,
      "watch_minutes_total": [15, 20], "likes": [4, 7], "follows": [0, 1],
      "saves": [1, 2], "comments": [1, 2], "shares_copy_link": [0, 1],
      "niche_searches": [0, 1], "off_niche_videos": [1, 2],
      "profile_setup": false, "gates": ["check_post_1_24h_views"],
      "post": {
        "enabled": true, "count": 1, "window_local": ["18:00", "22:00"],
        "pre_post_browse_minutes": [8, 12], "post_publish_stay_on_app_minutes": [10, 12]
      },
      "notes": "Days 5-14: max 1 post/day + 10-20m/day light browsing. If Post #1 stuck at 0-10 after 24h, pause & audit IP/device."
    }
  ]
}
```

#### Preset B: `tiktok_safe_7day.json` *(Recommended Default for Automated Android Phones)*
```json
{
  "preset_id": "tiktok_safe_7day",
  "platform": "tiktok",
  "tier": "safe",
  "target_timezone": "America/New_York",
  "active_windows_local": [["08:30", "11:00"], ["13:00", "16:30"], ["18:30", "22:30"]],
  "pre_checks": {
    "require_no_vpn_app_transport": true,
    "require_timezone_language_match": true,
    "require_gps_off": true,
    "require_no_conflicting_sim": true
  },
  "behavior_rules": {
    "niche_full_watch_ratio": [0.65, 0.75],
    "niche_rewatch_probability": 0.2,
    "off_niche_quick_skip_sec": [1.5, 4.5],
    "min_watch_pct_before_like": 0.8,
    "min_gap_between_sessions_hours": 4,
    "profile_edit_freeze_days_after_setup": 14,
    "no_bio_link_until_day": 14,
    "no_delete_video_hours": 24
  },
  "days": [
    {
      "day": 1, "phase": "rest_otlezka", "sessions": 1,
      "watch_minutes_total": [5, 10], "likes": [0, 2], "follows": [0, 0],
      "saves": [0, 0], "comments": [0, 0], "shares_copy_link": [0, 0],
      "niche_searches": [0, 0], "off_niche_videos": [2, 4], "live_watch_minutes": [0, 0],
      "profile_setup": false, "gates": [], "post": false,
      "notes": "True 24h cool-in (静置/отлежка). Brief 5-10m casual FYP scroll or pure rest, close app."
    },
    {
      "day": 2, "phase": "niche_seeding", "sessions": 2,
      "watch_minutes_total": [20, 25], "likes": [3, 5], "follows": [1, 2],
      "saves": [1, 2], "comments": [0, 0], "shares_copy_link": [0, 0],
      "niche_searches": [1, 2], "off_niche_videos": [2, 3], "live_watch_minutes": [0, 0],
      "profile_setup": false, "gates": [], "post": false,
      "notes": "1-2 niche searches, full-watch 3-5 top clips. Quick-skip unrelated FYP clips."
    },
    {
      "day": 3, "phase": "profile_setup_and_tagging", "sessions": 2,
      "watch_minutes_total": [25, 35], "likes": [5, 8], "follows": [1, 2],
      "saves": [1, 2], "comments": [0, 1], "shares_copy_link": [0, 1],
      "niche_searches": [1, 2], "off_niche_videos": [1, 2], "live_watch_minutes": [0, 0],
      "profile_setup": {"enabled": true, "fields": ["avatar", "display_name", "bio_no_link"], "one_shot_then_freeze": true},
      "gates": [], "post": false,
      "notes": "One-shot clean profile setup (no link) once FYP starts turning niche. Freeze profile edits 14 days."
    },
    {
      "day": 4, "phase": "deep_human_signals", "sessions": 3,
      "watch_minutes_total": [30, 40], "likes": [6, 10], "follows": [1, 3],
      "saves": [2, 3], "comments": [1, 2], "shares_copy_link": [1, 1],
      "niche_searches": [1, 1], "off_niche_videos": [1, 2], "live_watch_minutes": [2, 5],
      "profile_setup": false, "gates": ["like_stick_check"], "post": false,
      "notes": "Run Like-Stick Check on Day 3 likes. Brief 2-5m passive dwell in 1 niche LIVE + 1 copy-link share."
    },
    {
      "day": 5, "phase": "pre_launch_verification_and_draft", "sessions": 2,
      "watch_minutes_total": [20, 30], "likes": [6, 9], "follows": [1, 2],
      "saves": [1, 2], "comments": [1, 2], "shares_copy_link": [0, 1],
      "niche_searches": [0, 1], "off_niche_videos": [1, 2], "live_watch_minutes": [0, 0],
      "profile_setup": false, "gates": ["like_stick_check", "fyp_niche_min_60pct", "account_check_clean"], "post": false,
      "notes": "Confirm FYP >=60% niche & clean Account Check. Optional: transfer clip #1 via USB & save to Drafts."
    },
    {
      "day": 6, "phase": "first_post_launch", "sessions": 2,
      "watch_minutes_total": [20, 25], "likes": [5, 8], "follows": [0, 2],
      "saves": [1, 2], "comments": [1, 2], "shares_copy_link": [0, 1],
      "niche_searches": [0, 0], "off_niche_videos": [1, 2], "live_watch_minutes": [0, 0],
      "profile_setup": false, "gates": ["like_stick_check", "fyp_niche_min_60pct"],
      "post": {
        "enabled": true, "count": 1, "window_local": ["18:00", "22:00"],
        "pre_post_browse_minutes": [10, 15], "post_publish_stay_on_app_minutes": [10, 15],
        "fallback_if_gate_fails": "cooldown_48h_and_audit_env"
      },
      "notes": "Publish Post #1 evening EST. Stay on app 10-15m afterward. Do not refresh obsessively or delete <24h."
    },
    {
      "day": 7, "phase": "audit_and_steady_cadence", "sessions": 2,
      "watch_minutes_total": [15, 20], "likes": [4, 7], "follows": [0, 1],
      "saves": [1, 2], "comments": [1, 2], "shares_copy_link": [0, 1],
      "niche_searches": [0, 0], "off_niche_videos": [1, 2], "live_watch_minutes": [0, 0],
      "profile_setup": false, "gates": ["check_post_1_24h_views"],
      "post": {
        "enabled": true, "count": 1, "window_local": ["18:00", "22:00"],
        "pre_post_browse_minutes": [8, 12], "post_publish_stay_on_app_minutes": [10, 12]
      },
      "notes": "Check 24h views: >=200 healthy (continue 1/day through Day 14); 70-199 iterate hooks; 0-10 stop & audit IP/device."
    }
  ]
}
```

---

## 4. Instagram Reels Complete Warmup Guide (6-Day MVP & 12–14 Day Gold + Guardrails)

### 4.1 Why Instagram Warmup Is Completely Different from TikTok
TikTok uses an **interest-graph feed**, so light engagement trains your FYP quickly. Instagram runs a **Social-Graph Identity Probation** during Days 1–3: Meta's risk engine scores *write velocity*, *stacked write types* (follows + comments + profile edits together), and *session stability*. High writes on Days 1–2 do **not** warm an IG account faster — they trip `Action Blocked`, silent `0`-view suppression, or the **3D Video Selfie Checkpoint**.

### 4.2 Cross-Community Consensus Matrix (CN / RU / EN)

| Parameter | Chinese Consensus | Russian Consensus | English Consensus | **Unified Safe Standard** |
| :--- | :--- | :--- | :--- | :--- |
| **Day 0–1 Post-Login Rest** | `24–48h` (fresh) or `3–5d` (bought) | `12–24h` min (`3–5d` autoregs) | `12–24h` rest + `"This was me"` | **`12–24h` fresh**; **`24–48h` Ghost Settle** on bought/transferred accounts |
| **Profile Setup** | Stagger `1` field/day from Day 2–3; no links `11–14d` | Gradual Days 1–3; never change username; no links `14–21d` | Stagger Days 1–4; never change username `30–45d`; no links `14d+` | **`1` edit/day max** (Avatar Day 2, Bio Day 3–4); **zero links until Day `14+`** |
| **Day 1 Writes** | `0` follows, `0–5` likes, `0` comments | `0` follows, `0` likes, `0` comments Days 1–4 | `0` follows, `0–5` likes, `0` comments Days 1–2 | **`0` follows, `0–2` likes, `0` saves, `0` comments** |
| **Saves : Likes** | `2–3` likes + `1–2` saves per 10 Reels | `1` save/session during warmup | ML flags skewed save:like ratios | **`0` saves Day 1**; **`saves <= 25–40%` of likes** (after `>=70%` watch) |
| **Sessions & Hourly Cap** | `3–4 x 10–15m`; `<=20–30/hr` | `3–4 x 10–20m`; `10–15` likes/hr, `2–3` comments/hr | `2–3 x 10–15m` (`2–3h` gap); `10–15` actions/hr | **`2–3 x 10–15m` (`>=3h` gap)**; **`<= 10–15` writes/hr** |
| **First Story vs Reel** | Story Day 5–7; Reel Day 7–8 | Story Day 2–5; Reel Day 3–5 (churn) or 7–10 (safe) | Story Day 4–6; Reel Day 5–7 (MVP) or 8–10 (Gold) | **Story Day `4–5`**; **Reel Day `6` (MVP)** or **Day `10` (Gold)** |

**Pre-Flight Rules:**
- **Bought / Aged / Transferred Accounts:** Always add **Day 0 ("Ghost Settle")** first: log in, approve `"This was me"` in Accounts Center, scroll passively `3–5` min with **0 actions**, close app, and wait **`24–48` hours** before Day 1. Never change username for `30+` days or email/password until Day `5+`.
- **In-Session Delays & Staggering:** `15–45s` between likes, `30–90s` between follows, `60–120s` around comments, watch `>=70–100%` of a Reel before liking/saving. Offset multi-phone start times by `30–120+` minutes. **Zero DMs and zero bio links** during warmup.

### 4.3 Track A: Minimum Viable 6-Day Warmup (`instagram_mvp_6day` — Fresh Phone + Static IP)

| Day | Sessions (`>=3h` gap) | Watch Mix | Niche Search | Likes | Saves | Follows | Comments | Stories (Watch / Post) | Profile Setup & Posting |
| :---: | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- | :--- |
| **Day 1** | `2 x 10–12m` | Reels + Home (`70–100%` niche watch; skip off-niche) | `1` search (watch only) | `0–2` | **`0`** | **`0`** | **`0`** | Watch `3–5` / Post `0` | **Zero edits** (let IP/device settle `24h`). |
| **Day 2** | `2 x 10–15m` | Reels + Explore (niche + 1–2 mainstream) | `1` search | `3–6` | `0–1` | `0–2` (big niche pages) | **`0`** | Watch `5–8` / Post `0` | **Avatar ONLY** (unique image hash). |
| **Day 3** | `2 x 12–15m` | Reels + Home | `1–2` searches | `6–10` | `1–2` (`<=30%`) | `2–4` | `0–1` (`4+` words) | Watch `5–10` / Post `0` | **Bio ONLY** (short human bio, **NO links**). |
| **Day 4** | `2–3 x 10–15m` | Reels + Home + Following | `1` search | `8–14` | `2–3` (`<=30%`) | `3–5` | `1–2` (max `1`/sess) | Watch `8–12` / **Post `1` casual Story** | Optional: switch to **Creator** account (never same day as bio edit). |
| **Day 5** | `2–3 x 10–15m` | Reels + Explore (confirm niche feed) | `1` search | `10–16` | `2–4` (`<=30%`) | `3–6` | `1–2` (max `1`/sess) | Watch `8–12` / Post `0–1` Story | Check Day 4 Story impressions. Still `0` Reels (or 1 neutral static photo). |
| **Day 6** | `2 x 12–15m` | Reels + Home; **stay browsing `10–15m` AFTER post** | `0–1` | `10–15` | `2–4` | `2–5` | `1–2` | Watch `5–10` / Post `0–1` Story | **POST FIRST REEL** (`6–20s`, strong 2s hook, 2–4 tags, no watermarks). |
| **Day 7+** | `2 x 10–15m` | Daily consumer browse + post-upload browse | `0–1` | `10–20` | `2–5` | `3–6` | `1–3` | Watch `5–10` / Post `0–1` Story | **`1` Reel/day max** (`>50` views in `24h` = indexing passed!). |

### 4.4 Track B: Gold-Standard 12–14 Day Warmup (`instagram_safe_10day` — Aged / High-Value Brands)
*(Matches Timmy IG's empirically proven ~18–25 session threshold!)*

| Day | Sessions | Length | Niche Search | Likes | Saves | Follows | Comments | Stories (Watch / Post) | Profile Setup & Milestones |
| :---: | :---: | :---: | :--- | :---: | :---: | :---: | :---: | :--- | :--- |
| **Day 1** | `2` | `10–12m` | `0–1` | **`0`** | **`0`** | **`0`** | **`0`** | Watch `3–5` / Post `0` | Pure passive consumer. Approve `"This was me"`. **Zero edits.** |
| **Day 2** | `2` | `10–15m` | `1` | `2–5` | `0` | `0` | `0` | Watch `5–8` / Post `0` | Pure Reels watch-through training. **Zero edits.** |
| **Day 3** | `2` | `12–15m` | `1` | `5–8` | `1–2` | `1–2` | `0` | Watch `5–10` / Post `0` | **Avatar ONLY** (unique hash). |
| **Day 4** | `2–3` | `10–15m` | `1–2` | `8–12` | `1–3` | `2–3` | `0` | Watch `8–10` / Post `0` | **Bio ONLY** (**zero links**). |
| **Day 5** | `2–3` | `10–15m` | `1` niche + `1` off | `10–14` | `2–3` | `2–4` | `0–1` | Watch `8–12` / **Post `1` Story** | Optional: switch to **Creator** account. |
| **Day 6** | `2–3` | `10–15m` | `1` | `10–16` | `2–4` | `3–5` | `1–2` | Watch `8–12` / Post `0–1` Story | Add Story to Highlights. Verify `>=70%` niche feed. |
| **Day 7** | `1–2` *(Rest)* | `8–12m` | `0` | `4–8` | `1–2` | `0–2` | `0` | Watch `3–5` / Post `0` | **Human downtime day** (breaks robotic daily uniformity). |
| **Day 8** | `2` | `12–15m` | `1` | `12–18` | `2–4` | `3–5` | `1–2` | Watch `8–12` / Post `0–1` Story | **First Grid Post** (1 static photo or carousel, 3–4 niche tags). |
| **Day 9** | `2–3` | `12–15m` | `1` | `12–18` | `3–5` | `3–6` | `1–2` | Watch `8–12` / Post `1` Story | Confirm static post indexed cleanly. |
| **Day 10** | `2` | `12–15m` | `0–1` | `12–20` | `3–5` | `3–6` | `1–3` | Watch `8–12` / Post `0–1` Story | **POST FIRST REEL** (`6–15s`, trending/native audio). **Browse `10–15m` after.** |
| **Day 11** | `2` | `12–15m` | `0–1` | `15–20` | `3–5` | `4–6` | `2–3` | Watch `8–12` / Post `1` Story | **No Reel today** (check 24h views & green Account Status). |
| **Day 12** | `2` | `12–15m` | `0–1` | `15–22` | `3–6` | `4–7` | `2–3` | Watch `8–12` / Post `0–1` Story | **POST REEL #2** + `>=10m` post-upload browse. |
| **Day 13** | `2` | `12–15m` | `0` | `15–22` | `3–6` | `4–7` | `2–3` | Watch `8–12` / Post `1` Story | Check `Settings -> Account Status` all green. |
| **Day 14** | `2` | `12–15m` | `0–1` | `15–25` | `4–6` | `5–8` | `2–4` | Watch `8–12` / Post `0–1` Story | **POST REEL #3.** Steady **`1` Reel/day** unlocked (scale to `2/day` only after Week 3 if healthy). |

### 4.5 Five Hard Scheduler Guardrails to Bake Into `ClipMaker`
1. **Per-Session Ceiling:** `likes + saves + follows + comments <= 15` per session Days 1–7, and **max `1` comment per session** Days 3–7.
2. **Save-to-Like Lock:** `saves <= floor(likes * 0.35)` — never save without liking first and never save unless watched `>=70%`.
3. **Forced IP-Switch Cooldown:** If outbound IP/geo ever changes, **auto-pause all writes and uploads for `48h`** (`24h` silence/5m scroll).
4. **Action-Block Circuit Breaker:** On any `"Try again later"` / `"Action Blocked"` / silent like-revert, **halt writes for `48h`**, then resume at **50% caps** for 3 days.
5. **`3-Reel 0-View` Circuit Breaker:** If **3 consecutive Reels get literal `0` views** after `24h`, STOP uploading immediately! Check `Account Status` + proxy fraud score + video uniqueness -> run `72h` freeze (`10m/day` watch-only) -> post 1 raw 5-second phone-camera test clip with trending IG audio. If still `0` views after `24h` -> **retire the account**.

---

## 5. YouTube Shorts Complete Warmup & Week 1–4 Posting Ramp Guide

### 5.1 Google's 3D Risk Engine & Upload Trust Hierarchy
Google's 2025–2026 Risk Engine evaluates **Environment + Device + Cross-Product Behavior**. A brand-new Google account that *only* opens YouTube looks synthetic (`utmail.cn`, `ugoearn.com`, `trafficcardinal.com`):
- **Fresh Google Accounts (`новореги`/`新号`):** Require **`5–7` days minimum** (`7–14d` high trust) with daily **Google Search (`3–5`) + Google Maps (`1–2` US spots) + Gmail (`1–2`)** before Short #1.
- **Aged Google Accounts (`30+` days with real Gmail history):** Can compress Days 1–3 into Days 1–2 (`2–3` days YouTube-specific warmup).
- **Upload Pipeline Trust Hierarchy (Month 1):**
  1. **Official YouTube Mobile App (Highest Trust — MANDATORY Weeks 1–4):** Native Shorts ingestion, mobile hardware attestation, native thumbnail frame-picker (avoids desktop black-frame bug).
  2. **Desktop YouTube Studio (Medium Trust):** Viable only on isolated clean profiles once aged/warmed.
  3. **YouTube Data API v3 (`videos.insert`) (Lowest Cold Trust):** No dedicated Shorts endpoint; strictest spam/reputation thresholds (`Google Issue Tracker 573208191`). **NEVER use Data API on `<30`-day channels!** (See `desktop-vs-phone-hybrid-2026.md` for Post-20 graduation!)
- **Feature Eligibility Trap:** Unlock **Intermediate Features** (SMS verify) around Day 5–7. **Advanced Features** unlocks automatically via **~30 days of clean Channel History**, OR via Video/ID Verification. **Warning (`r/NewTubers`):** Video/ID Verification sometimes triggers a **`48–72h` re-indexing pause** with `0` feed impressions — if you verify early, do it on Day 5–6 and wait `48–72h` before Short #1, or simply let 30-day history unlock it naturally!

### 5.2 Complete 7-Day Google Ecosystem + YouTube Pre-Upload Schedule

| Day | Google Ecosystem (Search / Gmail / Maps) | YouTube Watch Mix | Likes | Subs | Comments | Channel & Profile Actions | Uploads |
| :---: | :--- | :--- | :---: | :---: | :---: | :--- | :---: |
| **Day 1** | Log in on US IP/TZ. Open Gmail (read welcome). `3–5` everyday US Google Searches + `1–2` US Maps lookups. | `10–15m` passive (2 long-form `3–5m+` deep). | **`0`** | **`0`** | **`0`** | **NONE** (`24–48h` bot-flag window). | `0` |
| **Day 2** | `3–5` Searches (click 2 sites) + `1` Maps route + read Gmail/subscribe 1–2 newsletters. | `20–25m` (`2–3` niche long-form via Search + `10m` niche Shorts). | `0–1` | `0` | **`0`** | **NONE.** | `0` |
| **Day 3** | `3–5` Searches + `1` Maps star/bookmark + check Gmail. | `25–30m` (half Search/long-form, half Shorts feed). | `1–2` | `0–1` (authority channel) | **`0`** | **NONE.** | `0` |
| **Day 4** | `3–5` Searches + Gmail check (optional recovery email). | `25–35m` (`2` niche long-form + `15–20m` niche Shorts). | `1–3` | `1` | **`0`** | **Create channel + Avatar ONLY.** | `0` |
| **Day 5** | `3–5` Searches + `1` Maps lookup. | `25–35m` (`1–2` long-form + `20m` Shorts + 1 Watch Later). | `2–3` | `1–2` | `0–1` (first EN niche comment) | **Banner (`2560x1440`) + Country = US.** Optional: SMS verify (Intermediate). | `0` |
| **Day 6** | `3–5` Searches + check Gmail. | `25–35m` (confirm **>=70% / ~8 of 12** recs match niche). | `2–4` | `1–2` | `1` | **Channel Description (ZERO external links).** *(Wait `48–72h` if doing Video/ID verify here.)* | `0` |
| **Day 7** | Light Gmail/Search check. | `20–30m` warm session around upload. | `2–3` | `0–1` | `0–1` | `1080x1920`, H.264/AAC, `15–45s`, Not Made for Kids, 1–3 hashtags. | **Short #1 (Mobile App ONLY)** |

### 5.3 Week 1–4 Early Posting Ramp & Recovery vs. Abandon Rules

| Phase | Channel Age | Max Cadence | Min Spacing | Upload Method | Graduation Gate |
| :--- | :---: | :--- | :---: | :--- | :--- |
| **Posting Week 1** | `7–13d` | **`3–4`/week (every `48h`)** — hard max `1/day` | `>= 24–48h` | **Mobile App ONLY** | `2–3` Shorts enter Shorts Feed (`>300–1,000+` views); zero `0`-impression locks. |
| **Posting Week 2** | `14–20d` | **`1` Short/day max** (`5–7`/week) | `>= 20–24h` | **Mobile App ONLY** | Consistent feed delivery; no cannibalization (`互相抢流量`). |
| **Posting Week 3** | `21–27d` | **`1` Short/day steady** (do NOT jump to `2–3/day`!) | `>= 20–24h` | **Mobile App ONLY** | Consistent `>1,000` views & approaching 30-day Channel History. |
| **Posting Week 4+** | `28–30+d` | **`1–2` Shorts/day max** | **`>= 8–12h`** (NEVER `<6h`) | **Mobile App** OR **Post-20 Desktop/API Graduation** | **Never `3/day` on a young single channel** — scale horizontally across channels instead. |

- **Non-Negotiable YouTube Red Lines:** Never delete & re-upload a 0-view Short inside `48h`; never post two Shorts `<6h` apart (G2G's 3-minute gap triggered instant throttling); zero external links in Month 1; never rapidly edit title/visibility right after upload; never use Data API v3 on `<30d` channels.
- **Recover vs. Abandon:**
  - *Recover (`G2G`/`Timmy` type — Studio friction or double-post, no API burst):* Stop uploading `7–14` days (do NOT delete dead Shorts), browse `10–15m/day` lightly, resume via **Mobile App ONLY** at `1` every `48h`.
  - *Abandon (`Loud Lobby` type — Data API burst dead `>14–30` days, or `5+` clean post-cooldown Mobile tests still `0 Shown in Feed`):* Retire the channel and rebuild cleanly (`7–10` days vs wasting months).

---

## 6. Russian & CIS UBT (`УБТ`) Field Playbook & Cross-Device Migration

Russian arbitrage communities (`TrafficCardinal`, `ProTraffic`, `Partnerkin`, `CPAlenta`, `CPA.live`, `FB-Killa`, `ZennoLab`, `Habr`, `4PDA`) are brutally pragmatic and split into two camps:
1. **Camp A — Burners (`Стратегия «Расходники»`):** `20–40m` feed training + **`3–5` native in-app drafts (`черновики`)** (even filming a blank wall + trending audio — a strong "human creator" signal!) + `12–24h` rest -> immediate test upload -> trash immediately if `0` views.
2. **Camp B — Long-Term Brands (`Долгосрочные сетки` — Queen Hora's model):** Aged stock (`1–3+` months) or clean self-regs + **`3–7` days structured behavioral farming (`нагул ПФ`)** + clean "white" starter clips before any funnel/CTA.

### 6.1 Key Russian Cross-Geo US Targeting Rules (`Залив на Бурж / США`)
- **Proxy Hierarchy:** **Mobile 4G/5G Proxies** (behind carrier CGNAT, nearly immune to IP hard-bans; best for TikTok & IG) > **Static Residential / ISP Proxies** (`1` proxy = `1` account strictly; great for YouTube & steady IG) >> **Datacenter / VPS Proxies** (including self-hosted V2Ray on Hetzner/DO/AWS — instant `0` views on TT/IG!).
- **Hardware & OS Scrub Checklist:**
  - **No Modded TikTok APKs (`ТикТок Мод`):** Serious RU teams abandoned Android TikTok mods in 2025–2026 because TikTok detects modified client signatures and hits `0` views. Always use official apps.
  - **Delete ALL non-English keyboards & system dictionaries:** Russian operators explicitly warn TikTok scans installed system keyboards!
  - **Lived-in Device Shell:** Don't leave the phone sterile — install normal everyday apps and snap a couple real camera photos.
  - **Anti-Leak Checkers:** `Scamalytics` fraud score `0–20`, `IPQualityScore` clean, `Whoer.net` `100%` (system TZ = IP TZ, zero DNS/WebRTC leaks). **Caveat (`AffMoment`):** *"TikTok is not Whoer"* — Safari green checks do not hide OS-level `tun0`, SIM carrier MCC, GPS, or Widevine IDs.
- **Perceptual Video Uniqualization (2025–2026):** Simple MD5-changing Telegram uniqualizer bots are **dead**. Platforms use computer vision + audio fingerprinting. Real uniqualization requires `1–2%` crop/zoom, `+/-1–2%` speed, subtle color/noise grade, fresh pacing cuts, stripped metadata, and clean/original/native audio.
- **The TikTok Rotation Loop (`«Круг»`):** Never hold `>2–3` TikTok accounts on one phone. On iPhone, operators run 3 accounts -> uninstall TikTok -> reset Network & Privacy settings -> rotate IP -> next 3. On Android, rotating past 3 requires full factory reset (and Widevine hardware ID STILL persists across resets!).
- **Cross-Device Migration Protocol (PC -> Phone or Phone A -> Phone B):**
  - Moving an account between x86 desktop and ARM phone triggers an **`80–90%` checkpoint rate** on IG/YT and frequent `0`-view locks on TikTok. Cookies from antidetect browsers cannot be injected into native mobile apps.
  - **If unavoidable:** Close old session cleanly -> wait **`1–2h` minimum** -> match exact city/static residential IP on destination device -> keep email/2FA/SMS ready -> observe mandatory post-transfer **`отлежка`** (`12–24h` TT / `24–48h` IG & YT of passive scrolling only, zero edits/uploads).

---

## 7. IP Switching, Android `VpnService` (`Use-Vpn: 1`), CAPTCHA Storms & `4d vs 14d` Recovery

### 7.1 The 4 Exact Mechanisms That Killed TikTok ALONE in Spaces `10/11/12`
1. **TikTok Client-Side VPN & Proxy Detection (`VPNInterceptor.java` + `libmetasec_ov.so`):**
   - `com/bytedance/touchpoint/data/interceptor/VPNInterceptor.java` enumerates `NetworkInterface.getNetworkInterfaces()` for `tun*`/`ppp*`/`wg*` and checks `NetworkCapabilities.TRANSPORT_VPN` -> silently injects **`Use-Vpn: 1`** into outbound anti-fraud paths (`ug_cheat_block_info`).
   - It ALSO checks `System.getProperty("http.proxyHost")` -> injects **`Is-Mockip: 1`** whenever an Android Wi-Fi manual HTTP proxy is configured (which also leaks TikTok's UDP/QUIC `libsscronet.so` traffic and local ISP DNS!).
   - Native `libmetasec_ov.so` reads `/proc/net/dev` and `getifaddrs()` directly and ships encrypted `msmodel_data` telemetry to `isnssdk.com`.
   - **Why YT & IG survived in Space 12:** YouTube and Instagram do not turn local `tun0` into an automatic 0-view kill switch when the exit IP is a clean static residential IP. TikTok does.
2. **Android Multi-User Spaces (`/data/user/10..12`) + Global TEE Widevine `MediaDrm` Contagion:**
   - Secondary users expose non-zero `UserHandle` and `/data/user/10..12` paths (flagged in CN `手机分身/多用户 99% 0播放` & BHW Android forensics).
   - While `ANDROID_ID` (SSAID) is isolated per user, **`MediaDrm.PROPERTY_DEVICE_UNIQUE_ID` comes from the hardware TEE globally — returning the EXACT SAME persistent chipset token across User 0, Space 10, Space 11, and Space 12!** Speed's detonation in Space 10 poisoned sibling Space 12 on the exact same Widevine chip.
3. **Login / CAPTCHA Storm Timer-Reset (`bdturing`):**
   - `15` login jobs / `6` CAPTCHAs (Timmy) and `27` login jobs / `8` CAPTCHAs (Speed) classify the account-device pair as high-confidence automation (`高风险/机器操作`). **Every retry resets and extends the penalty clock**, turning a 48h check into a multi-week 0-view freeze. **Rule:** Cap automated logins at `1` and halt on any CAPTCHA (already fixed in `a6ec8d9`).
4. **Active Baseband & Ambient Indonesia Geo Leaks (`拔卡 vs 废卡`):**
   - Simply pulling the SIM (`拔卡`) is **not enough** if the cellular radio stays awake: Android's baseband still scans emergency cell towers broadcasting Indonesia MCC `510` (`getNetworkCountryIso="id"`, `getAllCellInfo()`), and Wi-Fi BSSID / Bluetooth scanning leaks location.
   - **Fix:** **Airplane Mode ON -> Wi-Fi ON**, Location Services OFF, Wi-Fi/BT scanning OFF, English (US) only, manual US timezone (`am stop-user -f` before any TZ flip!), and optionally insert a cheap **dead/unactivated US SIM or eSIM (`废卡`, MCC `310/311`)**.

### 7.2 IP City-Hopping (`VA -> NY -> VA`) & Same-IP Collisions
- **TikTok:** Severe — city-hopping flags `"stolen account"` (`被盗号`) or `"mass-control bot"` (`机器群控`) -> instant 0-view isolation. Sharing an IP (`Speed` + `vtubers`) causes **chain contagion (`城门失火，殃及池鱼`)** when one account trips a CAPTCHA/flag, plus concurrent FYP throttling.
- **Instagram:** Moderate–Severe — tolerates one clean static-IP move (like Timmy IG), but city-hopping triggers `challenge_required` / reach cap, and **switching IPs during an active restriction resets Meta's trust timer**.
- **YouTube:** Low IP sensitivity on clean residential IPs (main killers are upload bursts, duplicate hashes, and API spam).

### 7.3 Tiered Recovery Manual: Why `4 Days` Failed & When `14 Days` Works

**Honest Verdict on Your 4-Day Rest Rule:** `4` days ONLY clears **Tier 1 soft rate-limits on an already clean environment**. Security, IP-hop, CAPTCHA-storm, and VPN-Space shadowbans require **`10–14` days** — matching your real `14–17` day recoveries on `G2G` and `Timmy YT`!

| Platform | Tier 1: Soft Rate-Limit *(Clean Env)* | Tier 2: Hard Shadowban *(IP hop, CAPTCHA storm, VPN/Space, burst)* | Severe / Burned Trust |
| :--- | :---: | :---: | :--- |
| **TikTok** | **`3–5` days** (`48–72h` min) | **`7–14` days** (`14d` reliable cutoff) | `21–30d` or permanent -> test once after 14d on clean hardware; if `0`, **abandon** |
| **Instagram** | **`2–4` days** (`48–72h` action-block) | **`10–14` days** (classic IG timeout lifts around Day 14) | `30+` days if *Account Status* has formal strike |
| **YouTube Shorts** | **`3–5` days** (minor test stall) | **`10–14` days** (classic "14-day Shorts reset") | `14–30d` if repeated delete-and-reupload loops; **retire** if dead post-API burst (`Loud Lobby`) |

**Mandatory 3-Phase Recovery Sequence (Do NOT Skip Phase 0!):**
1. **Phase 0 — Fix the Environment BEFORE Starting the Clock:** Resting Timmy/Speed TikTok for 13 days inside a broken `tun0` VPN Space accomplished nothing because the trigger never left. Move once to a verified clean non-VPN setup (`TRANSPORT_WIFI`, 100% Whoer, clean static IP), and **never switch IP again**.
2. **Phase 1 — Total Radio Silence (Days 1–4 soft / Days 1–7 hard):** Zero uploads, zero logins, zero likes/comments, **do NOT open the app**, and **do NOT mass-delete 0-view clips** (set to Private on TT if offending; check *Account Status* on IG). Opening or poking the app during a hot flag resets the cooldown timer.
3. **Phase 2 — Light Human Re-Warmup (Days 8–14, Clean Env Only):** Still **ZERO uploads**. `15–20` min/day casual scrolling + `3–5` spaced organic likes. *(YouTube Shorts can stay upload-dormant for the full 10–14 days.)*
4. **Day 15 Resume Test & Kill Switch:** Publish **1 completely fresh original clip** (native in-app camera clip or official Duet/Stitch on TikTok) and wait `12–24h`. If **2–3 clean test posts spaced `48h` apart** still hit `0–5` views (`0% For You` / `0 Shown in Feed`) on a verified clean device & non-VPN static IP -> **retire the account**. If a brand-new account on that same phone *also* gets `0` views -> **the phone's Widevine hardware ID is blacklisted for TikTok**.

---

## 8. Primary Sources Consulted (CN / RU / EN)

- **Chinese Communities:** `知乎` (Zhihu), `雨果跨境` (Cifnews), `知无不言` (Wearesellers), `出海笔记`, `B站` (Bilibili), `CSDN`, `掘金` (Juejin), `51CTO`, `V2EX`, `抖音官方` (Douyin Official), `utmail.cn`, `ugoearn.com`, `chuhaifa.net`, `hailuoshe.com`, `volcengine.com`, `baozang.app`, `maskfog.com`, `adspower.net`, `10100.com`, `bulianglin.com`, `imtiktoker.com`.
- **Russian / CIS Communities:** `TrafficCardinal`, `ProTraffic`, `Partnerkin`, `CPAlenta`, `CPA.live`, `CPA.RIP`, `FB-Killa`, `TraffHub`, `AffTrends`, `AffMoment`, `AffTimes`, `ZennoLab / ZennoClub`, `Inflowave`, `Dmark`, `Habr`, `VC.ru`, `4PDA`, `DTF`, `Lolz/Zismo`, `Sozai.app`, `Texterra.ru`, `Cyberyozh`.
- **English Communities & Technical Docs:** `BlackHatWorld` (BHW), `Reddit` (`r/TikTokMarketing`, `r/Tiktokhelp`, `r/TikTokLounge`, `r/InstagramMarketing`, `r/NewTubers`, `r/PartneredYoutube`, `r/shortsAlgorithm`), `Google / YouTube Help`, `Google Issue Tracker` (`573208191`, `568632365`), `GramAddict` / `Onimator` / `SuSocial` docs, GitHub Android TikTok APK reverse engineering (`VPNInterceptor.java`, `libmetasec_ov.so`, `libsscronet.so`, Widevine `MediaDrm`).
