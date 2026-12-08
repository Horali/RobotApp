# Why "Dead" Accounts Break Out on YouTube Shorts, While TikTok VPN Spaces Stay Dead (2026)

Date: 2026-12-08. This report reviews human-to-human creator and operator discussions across Chinese, Taiwanese, Russian/CIS, and English forums. Per user instruction, it excludes official platform help docs and PR statements. It contains zero forum or Discord usernames.

We also checked our local logs read-only (`ClipMaker/data/warmup.db`, `RobotApp/data/robot.db`, `ClipMaker/data/yt_stats.json`). That check verified exact upload times, titles, and engaged-view numbers.

---

## 1. Short Answer and Confidence Levels

| Question | Most Likely Explanation | Confidence |
|---|---|---|
| Why did our YouTube Shorts jump from `0–5` views to `1,111–1,596`? | Two layers acted together. First, stopping desktop bursts and posting slowly on the phone (`<=1/day`) after 14–16 days let G2G and Timmy re-enter feed tests (`26–100` views). Second, `1,100–1,600` is the standard Wave-1 Shorts test batch, not virality and not a binary ban lift. | **Medium-High** |
| Who is right: Owner or Opus? | Each side holds half the answer. Owner is right that channel throttles and daily test caps exist. Opus is right that trust is not binary on/off and each Short still faces clip-level checks. | **Medium-High** |
| Why did views drop right after each YouTube breakout? | Two hidden bugs in our logs, plus micro-seed rejection. Timmy's `5`-view Short went live **3 hours after** its `231`-view Short on Dec 7. G2G's `39` and `34` Shorts reused an identical raw stream title from the same VOD, and the `34`-view clip was a score-4 fallback. | **High** (log facts) / **Medium** (title vs hook weight) |
| Why did TikTok stay at `0–1` in Spaces 10 and 12, while YouTube hit `1,111–1,596` on the same phone? | Different trust anchors. YouTube checks Google Account trust plus stock Play Integrity and tolerates VPNs. TikTok locks onto hardware IDs, login storms, and network alignment. Moving Timmy and Speed to secondary users (`User 10/12`, shared Widevine ID) with `15–27` logins and `6–8` CAPTCHAs burned the environment. | **High** |
| Why did G2G TikTok recover from `0, 0` to `77, 74, 93` (under `200`)? | User 0 had no VPN, a local Indonesian IP, zero login storm, a slow 7-day warmup, and a separate APK (`trill`, distinct Widevine ID). `74–93` views is live FYP entry cut short by an English-clip vs Indonesian-viewer mismatch. | **Medium-High** |
| Does Instagram Reels show this pattern, and what do `0–3` likes mean? | Clean Instagram pages do show delayed breakouts (often posts 8–10) and drop-backs. CAPTCHA-hit, IP-flipped, clipped pages stay flat even when Account Status is green. Crucially, `0–3` likes cannot separate `0` views from `~120–165` views (`1–2%` cold like rate). | **High** (like-rate blind spot) / **Medium** (IG recovery) |

---

## 2. Forensic Check of Our Own Data (Two Hidden Bugs)

Our local upload logs revealed three facts that change how the view table reads.

### 1. Timmy YouTube's `5, 231` happened in reverse order, 3 hours apart
The summary table lists Timmy's Dec 7 posts as `5, 231`. The robot journal (`robot.db`) shows the true upload order on **2026-12-07**:
1. **06:08 WIB** (`WyDciAN4FOU`, *"Timmy celebrates the win then gets humbled instantly"*): **`231` views**. The robot could not read the link and marked it `unsure_after_post`.
2. **09:06 WIB** (`B8gj06z6kXM`, *"Timmy eliminates himself trying to find the enemy"*): **`5` views**. Because the 06:08 upload was `unsure`, a second Short went live **3 hours later**. Link reconciliation saved `02:18 UTC` before `02:19 UTC`, which inverted the sort order.

Timmy's true order is **`88 -> 53 -> 1,111 -> 231 -> 5`**. The normal next post got `231` views, not `5`. Only the same-morning second upload dropped to `5`.

### 2. G2G YouTube's `39` and `34` shared an identical raw stream title
G2G's Dec 5 breakout (`qImQY7t9ddE`, **`1,179` views**) used a hook title: *"He asks where the defense is right before an interception"*. The next two posts broke that pattern:
1. **Dec 6** (`L1hn8ra_ucA`, **`39` views**): titled *"Mahomes vs Stafford LIVE! Chiefs vs Rams TNF Week 13 Watch Party & Reaction #g2g #shorts"* from the same VOD (`twitch_2948508483`).
2. **Dec 7** (`5QDIdmFVPH0`, **`34` views**): exact identical raw stream title, same VOD, accepted manually as a weak `judge score 4` fallback.

### 3. Our own `yt_stats.json` confirms the `1,100–1,600` test-batch math
In March 2025, Dcard and Reddit creators reported that YouTube began counting every first-frame play as a `View`. Raw views jumped `2–3x` above older `Engaged views`. Our `yt_stats.json` for Loud Lobby's first Short (`BRuC9ZAy6qQ`) confirms this exact ratio:
- Raw `views`: **`1,139`** (later `1,192` live).
- `engaged_views`: **`729`** (`64.0%` stayed to watch), `70.7%` average view duration (`19 s`).
- Even with solid metrics, it flatlined at **`1,192` views**. All five sibling Shorts (`1,117–1,392`) and all three new breakouts (`1,179`, `1,111`, `1,596`) stopped in this same band.

---

## 3. YouTube Shorts: What Happened and Who Is Right (Owner vs. Opus)

Human-to-human reports span Reddit (`r/NewTubers`, `r/PartneredYoutube`, `r/SmallYTChannel`, `r/youtubers`), BlackHatWorld, Russian UBT forums, and Chinese/Taiwanese communities. Together, they point to a **two-layer gate**. Neither a pure binary shadowban nor a pure clip-only model explains every data point.

### Layer 1: Channel-level throttles and daily test caps (where Owner is partly right)
Operators across regions document channel-level gates that behave like a soft throttle:
1. **New-channel burst and automation locks:** Fresh channels that post fast or upload through automation often hit literal `0 Shown in feed`. On BlackHatWorld (Apr 2026), an operator getting `3k+` views from an iPhone dropped to "a few views" after moving to n8n. On V2EX (Oct 2024), multiple fresh and bought Gmail channels got `0` impressions on every upload. This fits Loud Lobby (6 Shorts in 3 days -> dead on Short 7), Kai Everyday (`3, 3, 2`), and our Nov 15–16 laptop Studio posts (`3, 0, 1, 0`).
2. **Step-down to micro-testing after weak streaks:** Reddit creators (Jan 2026, Jun 2026) report a clear step-down pattern. Several weak Shorts in a row cause YouTube to shrink feed tests from `~1,500` down to small micro-tests (`20–100`) or zero.
3. **Same-day second-Short cap (`0–5` views):** On `r/NewTubers` (Sep 2025, Nov 2025), small channels report a repeatable rule. A second Short posted **3–4 hours after the first** dies on the spot at `0–5` views. This directly matches Timmy's Dec 7 morning (`231` at 06:08 WIB -> `5` at 09:06 WIB).
4. **Resting 14–21 days is NOT proven magic (Medium-Low confidence):** Operator evidence on resting is split. Some Reddit and BlackHatWorld operators saw views return after pausing 4 days (Nov 2026) or 3 weeks (Dec 2025). Russian UBT teams also rest fresh accounts (`отлежка`) for 1+ days. However, **zero native Chinese or Taiwanese logs showed a 14–21 day pause lifting a `0`-view Shorts ban**. Two Taiwanese logs on Dcard and YouTube (Sep 2025) lost reach after resting. In our data, G2G and Timmy changed three things together after Nov 15–16: time passed, bursts stopped, and uploads moved to the phone. G2G's Dec 2 laptop post already rose from `0–3` to `26` before phone uploads started. Channel aging plus stopping bursts likely cleared the first-week throttle.

### Layer 2: Per-video originality and two-stage seed tests (where Opus is strongly right)
Even on an eligible channel, each Short still faces three per-video checks:
1. **Three-layer duplicate screening (silent `0–5` views, no strike):** A Chinese matrix engineer on Juejin (Apr 2026) documented three automated filters across 40–60 Shorts/week. Layer 1 checks visual frame hashes (catches crops, filters, and color tweaks). Layer 2 checks audio fingerprints (catches subtitle-only reuploads with original sound). Layer 3 checks cross-language subtitle and metadata similarity. On `r/NewTubers` (Apr 2025), a clipper tested the exact same stream moment from two sources. Clipped from YouTube it got `0–1` views; exported from Twitch two days later it got `1,000` views. BlackHatWorld and Reddit clippers (2026) likewise report heavily clipped livestream moments stalling at `0–5` with no strike.
   - **Fit with Speed:** After the same 14-day rest and phone switch that woke G2G (`26, 100`) and Timmy (`88, 53`), Speed stayed at `1, 5, 1`. Those three clips used the most-copied Expedia reveals from IShowSpeed's YouTube stream (`Kyv61l2vF6M`). On clip 4, a less-clipped moment jumped straight to **`1,596` views**. That favors per-clip duplicate screening over a late channel unban. Because this is `n=1`, we still need two more clips to confirm it.
2. **Micro-seed (`5–10` to `~100`) -> Wave-1 seed batch (`1,000–1,600`):** Operators across BlackHatWorld, Reddit, Russian UBT (`CPALenta`, `ubtspace`), and V2EX/PTT describe the same ladder:
   - **`0–5` views:** Literal `0 Shown in feed` (failed pre-feed duplicate, spam, or slot gate, or failed a 1-view probe).
   - **`20–100` views:** Entered a micro-seed test (`5–10` to `~100` feed impressions) and stopped after quick swipe-aways.
   - **`1,000–1,600` views:** Passed the micro-seed and received one standard Wave-1 feed batch (`первичка`), then flatlined on retention.
   - **Direct match:** A `r/NewTubers` creator (Jul 2026) saw our exact pattern: *"Several shorts are getting 0-5 views. One was 0-5 but then jumped to 1.5k recently, while the others continue to stay below 50."*
3. **Why G2G dropped from `1,179` to `39, 34`:** `39` and `34` are micro-seed failures, not a `0 Shown in feed` ban. Both Shorts came from the same VOD as the Dec 5 breakout and reused an identical generic livestream title. The Dec 7 clip was also a weak score-4 fallback. Operators do split on titles: partnered Redditors (May 2026) argue titles matter far less than the first 1–2 seconds of video. Smaller-channel threads warn that duplicate generic titles hurt topic routing and look mass-produced. Either way, weak hooks plus repetitive metadata explain `39` and `34` without a ban turning back on.

### Honest verdict on Owner vs. Opus
- **Owner's pure binary shadowban model falls short on two facts.** It cannot explain why Speed stayed at `1, 5, 1` after resting and jumped to `1,596` on a less-clipped moment. It also cannot explain why G2G dropped to `39, 34` right after `1,179`.
- **Opus's pure per-video model understates channel-level cliffs.** It does not fully explain why fresh-channel bursts (Loud Lobby, Kai Everyday), desktop automation (Nov 15–16), and same-morning double posts (Timmy Dec 7 `231 -> 5`) drop Shorts straight to `0–5`.
- **Best fit (Medium-High confidence):** YouTube runs **channel-level pacing and trust gates** ahead of **per-video duplicate screening and two-stage seed tests**. One `1,100–1,600` Short proves the channel can pass Layer 1. Holding views above `50` next requires `>=24 h` spacing, fresh clips, and strong 1–2 second hooks.

### Note on Chinese YouTube Shorts evidence gaps
Mainland China blocks YouTube, and deep Zhihu, WeChat, and Telegram groups sit behind logins. Public Chinese searches on "2 Shorts same day = 0 views" mostly return auto-translated English Reddit pages (`?tl=zh`). We excluded all auto-translated mirrors. Native Chinese and Taiwanese logs (V2EX, PTT, Dcard, NodeSeek, Juejin) are strong on the `~700–1,300` seed wave, 3-layer fingerprinting, and YouTube's VPN tolerance. They are thin on controlled 14–21 day rest tests.

---

## 4. TikTok: Why VPN Spaces Never Came Back While YouTube Broke Out

Chinese (`NodeSeek`, `V2EX`, `Cifnews`, `WeAreSellers`, `Maimai`, `DeepRouter`, `CSDN`), Russian (`TrafficCardinal`, `CPALenta`, `VC.ru`), and English (`Reddit`, `BlackHatWorld`, `XDA`) communities show **strong consensus (High confidence)** on TikTok.

### 1. TikTok does NOT show YouTube's "dead weeks -> sudden `1,100–1,600` breakout"
Operators contrast the two platforms sharply:
- **YouTube Shorts** uses a lenient network gate (`CPALenta` Nov 2024: *"YT anti-fraud is quite lenient"*). It anchors trust in the Google Account plus OS Play Integrity, which our unrooted Infinix passes in every space.
- **TikTok** (`libmetasec_ov.so` and `libsscronet.so`) anchors trust in physical hardware IDs, SIM/carrier data, IP purity, and login integrity. When environment trust fails, TikTok applies a hard binary FYP lock (`0% For You`).
- **Resting does not fix an active TikTok environment burn.** Chinese (`Maimai`, `Cifnews`), Russian (`TrafficCardinal`), and English (`r/TikTokLounge`) operators all agree on this point. Hard-locked accounts stay at `0` for months until replaced. Rare delayed spikes occur only on clean environments and usually fall straight back (`爆一条、死十条` — "one spikes, ten die").

### 2. Five stacked causes burned Spaces 10 and 12 (not VPN alone)
Our own data rules out "VPN alone = `0` views." Timmy (`140, 134`) and Speed (`159`) got views on Queen Hora's Samsung S25+ while running Super Proxy (a local Android VPN) with an Indonesian SIM. BlackHatWorld and NodeSeek operators agree that a local VPN alone does not force `0` views on a clean phone. Instead, **five stacked triggers (`风控连环套`)** burned Spaces 10 and 12 on the Infinix:
1. **Device transfer plus CAPTCHA login storm (strongest suspect):** Moving active accounts to a new phone, then running `15–27` login jobs with `6–8` CAPTCHAs flags the account as a bot farm (`CSDN`, `NodeSeek`, `Reddit`, `BHW`).
2. **Shared Widevine hardware ID across secondary Android users:** Our own Test T2 (`docs/debate/08-test-T2.md`) proved `MediaDrm` Widevine `deviceUniqueId` is identical across User 0 and User 10 for the same APK. Thus Spaces 10, 11, and 12 (`com.zhiliaoapp.musically`) share one hardware ID, matching XDA and `NodeSeek` reports. Android also exposes `/data/user/10/` and `UID >= 100000` (`ProAndroidDev`). BlackHatWorld operators warn that one burned space poisons sibling spaces on the same hardware.
3. **No SIM + on-device US VPN + IP flip + paused upload bug:** Missing a SIM lowers US trust ceilings (`Cifnews`). On-phone `tun0` proxies risk DNS/UDP leaks (`DeepRouter`, `NodeSeek`). Speed flipped from New York to Virginia on Dec 4. On Dec 7, slow VPN speed (`9–55 KB/s`) plus leaving Space 12 early paused Timmy's upload and caused **two TikToks to publish 1 minute apart** (`docs/morning-run-2026-12-07.md`).
4. **Old automation input (`adb`/`uiautomator2`/`AdbKeyboard`):** Every dead post before Dec 5 used the old robot input stack.
5. **Aggressive 3-day warmup:** Timmy and Speed sent `19–21` follows and `12–13` comments in 3 days. G2G sent only `5` follows across 7 days.

### 3. Why G2G TikTok recovered (`0, 0 -> 77, 74, 93`) and stays under `200`
- **Why it recovered:** G2G ran in User 0 with no VPN, a local Indonesian IP, zero login storm, and a slow 7-day warmup. It also runs `com.ss.android.ugc.trill`, which Test T2 confirmed receives a **distinct Widevine ID** from `com.zhiliaoapp.musically`. A V2EX log (Nov 2024) shows this same split: one TikTok account locked at `0` while a second account on the same phone gets normal views. G2G's Nov 17–18 `0, 0` was a temporary cooldown that cleared in 14 days.
- **Why `74–93` instead of `200–300`:** Across `r/TikTokLounge`, `Cifnews`, `36kr`, and `Sostav.ru`, `70–100` views is active FYP entry, not 0-view jail. Post-2024 initial TikTok test batches often stop at `70–100` views on newer accounts. In addition, `Cifnews` guides confirm that English clips posted from an Indonesian IP test on Indonesian-language viewers first. Fast 1–3 second swipe-aways cut the test pool short in the dozens.

### 4. Hidden TikTok lock telltales (zero-cost checks)
Even when Account Status claims `"No Violations"`, operators on `r/TikTokLounge` and `NodeSeek` check four live signs:
1. **"Add to Story"** disappears on new uploads.
2. **TikTok Promote** auto-rejects immediately without explanation.
3. **Follow bounce-back (`关注掉了`):** Following an account reverts to unfollowed after a refresh.
4. **Duet (`合拍`) and Raw Camera (`实拍`) tests** both return `0` views (`For You = 0%`).

---

## 5. Instagram Reels: Does It Have This Pattern, and What Do `0–3` Likes Mean?

1. **Likes-only reads create a blind spot (`High confidence`):** Public scraping reads only likes (`0–3` per Reel). On `r/InstagramMarketing`, creators report that cold non-follower Reels stuck in the `100–200` view test batch convert at **`1–2 likes per 100 views (1–2%)`**. That rate produces **`0–3` likes on `50–165` views**, matching Timmy IG's Dec 6 browser check (`123–164` views). Therefore, `0–3` likes cannot tell a live `~150`-view account (Timmy IG) apart from a dead `0`-view account (Speed IG).
2. **Two IG regimes from operators (`Medium confidence`):**
   - **Clean pages DO break out and drop back:** Reddit (`r/InstagramMarketing`) and BlackHatWorld operators report clean new pages sitting at `0` or `100–300` views for 1–3 weeks. Many break out around posts 8–10 (or on a 2–7 day delayed spike), then drop back for 3–5 Reels. A 2-week pause helps only established pages with an evergreen backlog.
   - **Burned setups stay flat behind green Account Status:** This pattern appears on BlackHatWorld, Russian UBT (`fb-killa.pro`, `trafficcardinal.com`), and Chinese guides (`cnblogs.com`, `socialecho.cn`). CAPTCHA loops, IP flips, shared device hardware, and light clip edits lock `Non-followers` reach at `0%`. Speed IG had all of those triggers (Virginia -> NY -> Virginia, one unfinished warmup day, and 5 CAPTCHAs). Account Status still shows all green. Operators discard accounts that get `0–10` views on a raw camera test (`废号` / `в утиль`).

---

## 6. What Our System Should Do Differently on Each Platform

*(Recommendations only. No code, config, phone, or account was changed.)*

### YouTube Shorts (highest return — works in VPN spaces)
1. **Enforce `>=24 h` spacing on small channels.** Never let an `unsure_after_post` retry launch a second Short the same day. Bring the space to front and reconcile the first post first.
2. **Block generic and duplicate titles.** Reject raw livestream titles and block identical titles within 14 days. Require a short hook title specific to the clip.
3. **Prefer Twitch/Kick VODs over heavily clipped YouTube streams.** When a campaign requires a YouTube stream, cut under-clipped moments and transform the first 2–3 seconds and audio.
4. **Judge clips on the first 1–2 seconds, not on rest length.** Treat `1,100–1,600` as Wave-1 seed completion, not permanent immunity. Treat `20–100` as micro-seed swipe rejection, not a shadowban.
5. **Read `Shown in feed` before resting a `0–5` channel.** Separate `0 Shown in feed` (throttle, duplicate, or slot cap) from `20–100` micro-seed rejections. Never delete and re-upload stalled Shorts.
6. **Keep new channels on mobile at `1/day` in Month 1.** Keep `YouTube Data API` strictly opt-in for aged, graduated channels (Test T5).

### TikTok (stop spending clips in burned spaces)
1. **Pause campaign posts on Timmy and Speed in Spaces 10 and 12 until Test T0 passes.** Passive 4-day or 14-day rests will not clear a device-transfer + CAPTCHA + secondary-user lock.
2. **Never move an active TikTok account across phones.** Warm up and post on the same phone and static IP from day 1. Cap login tries at 2/day and stop on the first CAPTCHA.
3. **Do not mix US-VPN TikTok secondary users (`User 10/12`) with local no-VPN TikTok (`User 0`) on one phone.** Test T2 proved shared Widevine IDs across spaces for `musically`. For clean US TikTok, test a dedicated phone on owner User 0 with a clean static residential or mobile IP. Use a router proxy if Test T1 confirms VPN hurts, plus airplane mode + Wi-Fi or a dead US SIM.
4. **Keep the space in front until TikTok finishes uploading.** Never leave early and cause two uploads to land 1 minute apart.
5. **Do not mark G2G (`74–93`) as dead.** Its ceiling reflects English clips testing on Indonesian viewers. US reach requires a clean US IP environment, not longer rests on an Indonesian IP.

### Instagram Reels (fix visibility before deciding)
1. **Read Reel `Views` and `Non-followers %`, not likes.** Check Professional Insights or the browser Reels tab so Timmy (`~150` views) is separated from Speed (`0` views).
2. **Run one native-camera test on Speed IG before spending more clips.** If it gets `0–10` views after 48 hours, retire Speed IG.
3. **Keep one static IP and finish all warmup actions.** Never flip proxy cities mid-account and never graduate an account with zero warmup actions.

---

## 7. Cheap Tests to Check Every Open Claim

These tests cost almost nothing and coordinate with Tests `T1–T5` in `docs/debate/07-opus-closing.md`.

| Test | Cost & Target | Steps | Decision Rule |
|---|---|---|---|
| **Y1. Speed YT Clip vs. Shadowban Check** | 2 queued clips, 2 days, Speed YT (Space 10) | 1. Post 1 under-clipped or Twitch clip `>=24 h` after Dec 7.<br>2. Post 1 heavily clipped Expedia reveal `>=24 h` later (or track Dec 8 clip `305`). | Fresh `>=100–1,500` and copied `0–5`: confirms clip duplicate filter.<br>Both `>=100–1,500`: confirms channel trust recovered.<br>Both `0–5`: Dec 7 `1,596` was one lucky micro-seed pass. |
| **Y2. Studio `Shown in feed` + Native Camera Control** | 5 min read + optional 1 test Short | 1. Record `Shown in feed` and `Stayed to watch %` for the `0–5`, `34–39`, and `1,100–1,596` Shorts.<br>2. If any channel has `0 Shown in feed` on 3 unique clips, post one 5–10 s native camera Short. | Clips `0` and native camera `>=500`: proves clip/duplicate filter.<br>Both `0`: proves channel/device throttle.<br>`Shown in feed = 30–100` on `34–39`: proves hook swipe-away. |
| **Y3. G2G Fresh VOD + Hook Title Check** | Next 2 daily G2G YT posts | 1. Post 2 fresh-VOD G2G clips `>=24 h` apart with unique hook titles (judge score `>=6`). | Returns to `>=100–1,500`: confirms Dec 6–7 `39, 34` drop came from weak fallback clips and raw titles. |
| **T0. TikTok Lock Telltales + Duet / Samsung Split** | 5 min check + 1 non-campaign clip on Timmy TT | 1. Check for missing **Add to Story**, **Promote** auto-reject, and follow bounce-back.<br>2. Post one 5 s Duet (`合拍`) or raw camera video in Space 12.<br>3. Optional: post 1 Timmy clip by hand on Queen Hora's Samsung (same NY proxy). | Telltales trigger + Duet `0` (`For You = 0%`): confirms Space-12 burn.<br>Samsung `>=100` while Space 12 `0`: proves Infinix Space 12 is the killer. |
| **I1. IG Insights Read + Native Camera Control** | 5 min read + 1 raw 5 s Reel | 1. Read **Views** and **Non-followers %** on Timmy IG and Speed IG.<br>2. Post one 5 s original camera Reel on Speed IG and wait 48 h. | Timmy `100+` views & `>0%` non-followers: Timmy IG is alive.<br>Speed raw Reel `0–10` views & `0%` non-followers: retire Speed IG. |

---

## 8. Evidence Log (Human-to-Human Public Sources Only)

All links are verified canonical URLs from public search results. Strength uses two levels: **Repeated by many operators** or **One person**. Official platform docs and PR were excluded.

### A. YouTube Shorts — Seed Waves, Drop-Backs, Resting, Same-Day Caps, and Clipping

| Source | Date / Age | Strength | Short Quote & Relevance | Link |
|---|---|---|---|---|
| Reddit `r/NewTubers` | 2026-07-24 | One person | *"Several shorts are getting 0-5 views. One was 0-5 but then jumped to 1.5k recently, while the others continue to stay below 50."* — Exact interleaved breakout and drop-back. | [r/NewTubers thread](https://www.reddit.com/r/NewTubers/comments/1v4vdmp/youtube_shorts_suddenly_dropped_to_050_views_but/) |
| Reddit `r/NewTubers` | 2025-07-15 | Repeated by many operators | *"on average, I'd get 1500 views when I post. Then they tick up to about 2500 before tapering off."* — Standard Wave-1 Shorts test ceiling. | [r/NewTubers thread](https://www.reddit.com/r/NewTubers/comments/1m0l17n/shorts_seem_to_be_so_fickle/) |
| Russian UBT `ubtspace.com` | 2025-11-24 | Repeated by many operators | *"каждый ролик в YouTube Shorts стабильно набирает около 1000 просмотров, после чего охваты резко обрываются... Это не 'теньбан'"* ("Every Short hits ~1,000 views then stops; not a shadowban.") | [ubtspace article](https://ubtspace.com/youtube/pochemu_youtube_shorts_ne_nabiraet_prosmotry_prichiny_analiz/) |
| Russian UBT `cpalenta.ru` | 2024-11-22 | Repeated by many operators | *"уже в течение суток ваши видосы должны получить первички (500-1000 просмотров на каждом)"* / *"антифрод у YT достаточно лояльный"* ("Aged accounts get 500–1,000 seed views in 24 h; YT anti-fraud is quite lenient.") | [CPALenta guide](https://cpalenta.ru/vneshniy-trafik-zaliv-s-youtube-shorts-i-tiktok/) |
| BlackHatWorld | 2025-05-05 | Repeated by many operators | *"some videos will get like 500-1,000 views, then rest like 0-5"* / *"showing it to the smaller audience first (5-10 people)"* — Micro-seed gating on a clean US 5G phone. | [BHW thread](https://www.blackhatworld.com/seo/getting-0-views-on-youtube-shorts-how-to-fix.1711427/) |
| Reddit `r/NewTubers` | 2026-01 | Repeated by many operators | *"Shorts underperform for a few uploads in a row, causing YouTube to throttle distribution and switch to micro-testing instead of mass push."* | [r/NewTubers thread](https://www.reddit.com/r/NewTubers/comments/1qq9nt7/sudden_shorts_drop_from_1k_views_to_50_analytics/) |
| Reddit `r/NewTubers` | 2026-08-12 | Repeated by many operators | *"my next few Shorts started getting 0 shown in feed. Not low views. Literally 0 Shorts Feed distribution."* — Confirms pre-feed cutoff vs swipe-away. | [r/NewTubers thread](https://www.reddit.com/r/NewTubers/comments/1vmidgj/i_think_i_figured_out_what_was_causing_my_shorts/) |
| Reddit `r/NewTubers` | 2025-09-17 | Repeated by many operators | *"when i decide to upload another 4 hours later, the second one dies on the spot."* — Matches Timmy Dec 7 (`231` at 06:08 -> `5` at 09:06). | [r/NewTubers thread](https://www.reddit.com/r/NewTubers/comments/1njj4xa/is_there_a_lore_reason_why_the_second_short_you/) |
| Reddit `r/NewTubers` | 2025-11-03 | Repeated by many operators | *"got an impressive 1.5k views, and today I have uploaded the second short which got 0, like zero views after 6 hours."* | [r/NewTubers thread](https://www.reddit.com/r/NewTubers/comments/1omx24t/firs_youtube_short_got_15k_views_second_short_got/) |
| Reddit `r/NewTubers` | 2025-04-14 | One person | *"The clip I made on YouTube was at 0 or 1 views, while an exact copy exported from Twitch to YouTube was at 1000 views."* — Direct YouTube-vs-Twitch clip test. | [r/NewTubers thread](https://www.reddit.com/r/NewTubers/comments/1jzavtl/small_trick_i_found_that_boosts_shorts_at_least/) |
| Chinese `Juejin` | 2026-04-15 | One person (engineering log) | *"简单的画面裁切、加滤镜、调色阶，这层全部拦得住... 直接保留原声、只换字幕的视频，这层会被识别为重复内容"* ("Crops/filters and original-audio reuploads fail 3-layer fingerprinting; Data API ran 40–60/wk cleanly.") | [Juejin engineering log](https://juejin.cn/post/7628805546957062207) |
| BlackHatWorld | 2026-04-08 | Repeated by many operators | *"on Iphone at first, there were... more than 3k views, but then I uploaded videos through N8N, and I got a few views"* — Native mobile vs automation gap. | [BHW thread](https://www.blackhatworld.com/seo/what-happened-for-my-youtube-shorts.1806896/) |
| BlackHatWorld | 2025-12-25 | Repeated by many operators | *"After the 3 weeks, I started to again publish shorts and the shorts started getting views."* — Pro-rest case; also flags reused plot/script suppression. | [BHW thread](https://www.blackhatworld.com/seo/youtube-shorts-get-0-views.1781975/page-2) |
| Reddit `r/NewTubers` | 2026-07-22 | One person | *"my shorts are getting views again... Didn't do anything different."* — Counter-case: recovery without resting. | [r/NewTubers thread](https://www.reddit.com/r/NewTubers/comments/1v2uacs/did_anyones_shorts_views_get_back_to_normal_after/) |
| Taiwanese `Dcard` | 2025-03-31 | One person (corroborated on Reddit) | *"現在的觀看次數都是灌水過的，大概會比以前多個兩三倍，但是錢錢也不會變多"* ("March 2025 Shorts view counts inflated 2–3x without raising revenue.") | [Dcard post](https://www.dcard.tw/f/youtuber/p/258426662) |
| Taiwanese `Dcard` | Date not shown | One person | *"前陣子因為 2 個禮拜都沒有發片所以觀看次數和平常比起來有點下降了"* ("Pausing uploads 2 weeks lowered views below normal.") — Counter-evidence to resting. | [Dcard post](https://www.dcard.tw/f/youtuber/p/236400737) |
| Taiwanese creator case (`YouTube`) | 2025-09-21 | One person | *"流量在第一週掉得不多，但之後卻是斷崖式下跌"* ("Resting triggered a cliff drop after week one; two months recovered only half.") | [TW creator case](https://www.youtube.com/watch?v=OJnhVa-yPQ4) |
| Chinese `V2EX` | 2026-09-11 | One person | *"第一条视频喜提 3 views……换成英语听力挑战以后，两条 Shorts 分别跑到了 700+ 和 1000+"* ("First video got 3 views; switching format pushed two Shorts to 700+ and 1,000+.") | [V2EX thread](https://www.v2ex.com/t/1241354) |
| Chinese `V2EX` | 2024-10-28 | Repeated by many operators | *"我搞了几个gmail开频道，全部0推荐0播放……如果买的账号的话，也会0播放"* ("New and bought Gmail channels all hit 0 impressions/views.") | [V2EX thread](https://jp.v2ex.com/t/1084263) |
| Taiwanese `PTT C_Chat` | 2025-05-26 | One person | *"初期結果不太理想！！最近好像是因為做到...short, 開始起死回生,總算有破千"* ("Early Shorts flopped; a trending topic revived the channel past 1,000 views.") | [PTT C_Chat post](https://www.ptt.best/bbs/C_Chat/M.1748237609.A.83C.html) |
| Reddit `r/NewTubers` | 2026-05-13 | One person (split debate) | *"titles are irrelevant when it comes to YT shorts if u are facing 0 views problem."* — Counter-view on G2G duplicate titles; opening 1–2 s hook may dominate. | [r/NewTubers thread](https://www.reddit.com/r/NewTubers/comments/1tcelgk/the_only_way_to_fix_the_0_views_problem_on/) |
| Reddit `r/NewTubers` | 2026-05 | Repeated by many operators | *"deleting and immediately reuploading the same content flags your account as spammy behavior"* — Strong consensus against delete-and-reupload loops. | [r/NewTubers thread](https://www.reddit.com/r/NewTubers/comments/1ti20c5/23_shorts_got_views_now_suddenly_0_views_on_every/) |
| Reddit `r/youtubers` | Late 2026 | Repeated by many operators | *"entire channel went from millions of views to nearly zero impressions overnight"* — Late-2026 crackdown on minimally edited clipping channels. | [r/youtubers thread](https://www.reddit.com/r/youtubers/comments/1y8a64h/abrupt_drop_in_views_of_short_videos_across_all/) |
| BlackHatWorld | 2025-04-30 | Repeated by many operators | *"I have used VPN for months and have not had any problems"* — Confirms YouTube tolerates VPNs far better than TikTok. | [BHW thread](https://www.blackhatworld.com/seo/which-proxy-for-multiple-youtube-channels.1710061/) |

### B. TikTok — Hardware/Multi-User/Login-Storm Lock vs. `70–100` Recovery

| Source | Date / Age | Strength | Short Quote & Relevance | Link |
|---|---|---|---|---|
| Chinese `Maimai` | 2024–2026 (date not shown) | Repeated by many operators | *"根基出了硬伤，养一个月也改变不了0播放"* ("If the environment foundation has a hard flaw, warming for a month will not fix 0 views.") | [Maimai operator note](https://maimai.cn/article/detail?fid=1785144918&efid=pl0d-q_dGwAUFX7fXG3WgQ) |
| Chinese `Cifnews` | 2024–2026 (date not shown) | Repeated by many operators | *"经过'合拍测试'后播放量依然雷打不动全为0，持续超过7到14天…果断弃号"* ("If Duet test stays 0 past 7–14 days, abandon the account.") | [Cifnews guide](https://m.cifnews.com/article/119761) |
| Chinese `NodeSeek` | 2024–2026 (date not shown) | Repeated by many operators | *"如果关注后刷新又变回红色…出现'0播+无法关注+频繁要验证码'…新号建议直接弃号"* ("Follow reverting + 0 views + frequent CAPTCHAs: abandon new accounts.") | [NodeSeek thread](https://www.nodeseek.com/post-354848-1) |
| Chinese `CSDN` | 2025–2026 (date not shown) | Repeated by many operators | *"更换设备登录，直接打破了原有的'设备指纹'记录…打上'疑似机器人/群控号'的标签"* ("Device switch + login storm breaks hardware fingerprint and flags account as a bot farm.") | [CSDN article](https://blog.csdn.net/u012565335/article/details/145491337) |
| Chinese `V2EX` | 2024-11 | Repeated by many operators | *"两个账号在同一个手机上用同样的网络一个号固定 0 播放,一个号基础播放 300 左右"* ("Same phone and network: one TikTok account locked at 0, another gets ~300.") | [V2EX thread](https://www.v2ex.com/t/1086128) |
| Chinese `Cifnews` | 2024–2026 (date not shown) | Repeated by many operators | *"初期会优先推给当地本土语言用户…秒划走…就会定格在几十播"* ("Pushed first to local-language viewers -> fast swipes cap views in the dozens.") — Explains G2G's `74–93`. | [Cifnews guide](https://m.cifnews.com/article/125115) |
| Chinese `Cifnews` | 2024–2026 (date not shown) | Repeated by many operators | *"单纯拔卡本身不会直接导致0播…但在风控较严时权重上限不如插卡"* ("No-SIM alone does not force 0 views, but lowers US trust ceilings.") | [Cifnews guide](https://m.cifnews.com/article/126475) |
| Chinese `36kr` | 2024–2026 (date not shown) | One person (corroborated) | *"内容供给的增长速度远超用户注意力的增长速度…初始曝光自然就被摊薄了"* ("Content supply outpaces attention, shrinking initial exposure per video.") | [36kr article](https://m.36kr.com/p/4095842239665797) |
| Chinese `DeepRouter` | 2024–2026 (date not shown) | Repeated by many operators | *"读取/proc/net/dev或NetworkCapabilities…检查tun0…TelephonyManager读取MCC/MNC"* — Technical summary of Android VPN and SIM checks. | [DeepRouter article](https://deeprouter.org/article/use-official-tiktok-without-removing-the-sim-card-android) |
| `ProAndroidDev` | 2024–2026 (date not shown) | One person | *"The presence of a non-zero user ID segment strongly indicates a secondary profile or OEM clone"* — Shows `/data/user/10/` exposure. | [ProAndroidDev post](https://proandroiddev.com/preventing-android-app-cloning-e3194269bcfa) |
| GitHub technical analysis | 2024–2026 (date not shown) | One person | *"libmetasec_ov.so reveals that the library acts as a persistent device-profiling engine"* — TikTok's hardware-anchored risk engine. | [Native library analysis](https://github.com/akitaonrails/tiktok_analysis/blob/main/docs/13-native-library-analysis.md) |
| Reddit `r/TikTokLounge` | 2024–2026 (date not shown) | Repeated by many operators | *"accounts that remained permanently locked at 0 views for months, forcing creators to completely abandon them"* — Passive rest fails on hard-locked TikTok accounts. | [r/TikTokLounge thread](https://www.reddit.com/r/TikTokLounge/comments/1tsbxzz/tiktok_shadowban_0_views_finding_a_solution/) |
| Reddit `r/TikTokLounge` | 2024–2026 (date not shown) | Repeated by many operators | *"disappearance of the 'Add to Story' option on new uploads"* / *"TikTok Promote... immediate, automated rejection"* — Hidden lock telltales. | [r/TikTokLounge thread](https://www.reddit.com/r/TikTokLounge/comments/1umu8k9/tiktok_shadowban_solved/) |
| Reddit `r/TikTokLounge` | 2024–2026 (date not shown) | Repeated by many operators | *"for newer accounts, niche topics, or restricted profiles, this initial test pool frequently flatlines even lower—at 70, 80, 90, or strictly under 100 views"* | [r/TikTokLounge thread](https://www.reddit.com/r/TikTokLounge/comments/1yb645g/why_do_all_my_tiktok_videos_get_stuck_at_70100/) |
| XDA Forums | 2024–2026 (date not shown) | Repeated by many operators | *"the MediaDrm ID remains identical across secondary users, guest profiles, and separate user spaces on the same physical device"* — Matches Test T2. | [XDA thread](https://xdaforums.com/t/overcoming-static-mediadrm-id-and-fingerprinting-for-multi-account-isolation-grapheneos-vs-rooted-setup.4781380/) |
| BlackHatWorld | 2024–2026 (date not shown) | Repeated by many operators | *"getting a permanent or instant 0 views on new uploads isn't usually just a proxy error; it's a device trust or environment fingerprint issue"* | [BHW phone-farm thread](https://www.blackhatworld.com/seo/i-bought-a-20-android-farm-box-0-views-on-tiktok.1820225/) |
| Russian `TrafficCardinal` | 2024-09-07 | Repeated by many operators | *"сейчас не всегда спасает и связка прокси + VPN... Соцсеть палит определенные параметры в устройстве"* ("Even proxy+VPN often fails; TikTok reads device parameters.") | [TrafficCardinal guide](https://trafficcardinal.com/post/zaliv-ubt-tiktok-bez-emulyatorov-v-2024-godu) |
| Russian `TrafficCardinal` | 2024–2026 (date not shown) | Repeated by many operators | *"если вы только создали профиль, выложили видео и получили 0 просмотров — эксперты рекомендуют не тратить время на реанимацию"* ("Do not waste time reviving 0-view profiles.") | [TrafficCardinal guide](https://trafficcardinal.com/post/prichiny-tenevogo-bana-v-tiktok-i-sposoby-ikh-izbezhat) |
| Russian `Sostav.ru` | 2024–2026 (date not shown) | One person | *"Алгоритм TikTok показывает видео небольшой группе пользователей (обычно до 100 человек)."* ("TikTok shows a video to a small group, usually up to 100 people.") | [Sostav blog](https://www.sostav.ru/blogs/293996/108166) |

### C. Instagram Reels — Like-Rate Blind Spot, Breakout Swings, and Burned Accounts

| Source | Date / Age | Strength | Short Quote & Relevance | Link |
|---|---|---|---|---|
| Reddit `r/InstagramMarketing` | 2024–2026 (date not shown) | Repeated by many operators | *"getting stuck in the 100–200 view range with minimal engagement (like 0 to 3 likes)"* / *"1 to 2 likes per 100 views (1-2%)"* — Proves `0–3` likes hides `~150` views. | [r/InstagramMarketing thread](https://www.reddit.com/r/InstagramMarketing/comments/1xbnzbq/brand_new_account_2_days_old_getting_under_200/) |
| Reddit `r/InstagramMarketing` | 2024–2026 (date not shown) | Repeated by many operators | *"most users report that the algorithm breaks through the initial dead phase around post 8 to 10"* — Clean IG accounts do break out after an initial dead run. | [r/InstagramMarketing thread](https://www.reddit.com/r/InstagramMarketing/comments/1y7b89b/new_account_0_views/) |
| Reddit `r/InstagramMarketing` | 2024–2026 (date not shown) | Repeated by many operators | *"the next 3 to 5 videos stall out completely at 100–1,000 views"* — Post-breakout drop-back also occurs on clean IG pages. | [r/InstagramMarketing thread](https://www.reddit.com/r/InstagramMarketing/comments/1vqzcex/decline_of_views_after_one_reel_exploded/) |
| Reddit `r/InstagramMarketing` | 2024–2026 (date not shown) | Repeated by many operators | *"Account Status shows all green with no explicit guidelines violations, yet their content still fails to push out to the non-follower seed audience"* | [r/InstagramMarketing thread](https://www.reddit.com/r/InstagramMarketing/comments/1oydmju/all_posts_stuck_at_0_views_is_my_ig_account/) |
| BlackHatWorld | 2024–2026 (date not shown) | Repeated by many operators | *"Warming up these specific accounts rarely saves them; they are effectively 'cooked' from day one"* — Burned 0-view IG accounts stay flat. | [BHW thread](https://www.blackhatworld.com/seo/zero-views-is-the-account-dead.1818108/) |
| BlackHatWorld | 2024–2025 (date not shown) | Repeated by many operators | *"When you trigger a checkpoint or captcha, your account's trust score takes an immediate hit."* | [BHW thread](https://www.blackhatworld.com/seo/how-do-you-handle-shadowbans-on-instagram-in-2025.1760746/) |
| Russian UBT `trafficcardinal.com` | 2024–2026 (date not shown) | Repeated by many operators | *"Если просмотры пошли (хотя бы базовые 100–300 views) — аккаунт живой. Если намертво встали нули — профиль получил внутренний флаг."* ("100–300 views = alive; dead zero = internal flag.") | [TrafficCardinal 2026 IG guide](https://trafficcardinal.com/post/kak-lit-ubt-s-instagram-v-2026-godu) |
| Russian UBT `fb-killa.pro` | 2024–2026 (date not shown) | Repeated by many operators | *"Базовые инструменты вроде зеркалирования или микро-кропа в CapCut больше не работают."* / *"Проще выбросить этот расходник"* ("Light edits fail; easier to discard burned accounts.") | [fb-killa thread](https://fb-killa.pro/threads/obxodim-ban-0-prosmotrov-i-plashku-neoriginalnyj-kontent-v-tiktok-i-shorts-krash-test-oblachnogo-ffmpeg-unikalizatora-5600-prosmotrov-so-starta.35074/) |
| Chinese `cnblogs.com` | 2024–2026 (date not shown) | Repeated by many operators | *"轻度/中度违规（约 7–14 天）... 重度违规 / 账号降权（约 30 天或更久）"* ("Mild throttle takes 7–14 days; severe downgrade takes 30+ days.") | [CNBlogs IG notes](https://www.cnblogs.com/socialecho/p/20020791/instagram-reels-limit-solutions) |
| Chinese `socialecho.cn` | 2024–2026 (date not shown) | Repeated by many operators | *"如果一条视频的曝光中 Non-followers（非粉丝）占比为 0，且持续多条如此，说明账号已被深度限流"* ("0% non-follower reach across multiple Reels confirms deep throttling.") | [SocialEcho guide](https://www.socialecho.cn/blog/docs/instagram-shadowban-fix) |
