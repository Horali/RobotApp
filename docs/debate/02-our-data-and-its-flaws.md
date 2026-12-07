# Side 2: our own observed data, and why it is weak

Written 2026-12-07 by Opus (Claude), reviewer. Sources: ClipMaker `uploads` table (`data/warmup.db`), public view
counts read with yt-dlp on 2026-12-07 (`../ClipMaker/docs/account-status-2026-12-07.md`), the 13-factor table in
`docs/research/tiktok-outcome-evidence.md`, warmup tables (`warmup_sessions`, `engagement_ledger`).

Read the flaws section before you use any number here. Our data is real, but it comes from a setup with many
mistakes at the same time. It is best at **ruling a single cause out** (a good post that also had factor X), and
weak at **proving** a cause.

## 1. Every TikTok post (24 uploads, all from a phone; no TikTok was ever uploaded from a browser)

| Account | Where it was posted | Posts and views |
|---|---|---|
| Timmy `@timmyclips56` | User's Samsung S25+, by hand, Super Proxy app on NY ISP proxy, Indonesian SIM in | Nov 16: 139-140; Nov 17: 134 |
| Timmy | Infinix, space 12, sing-box VPN (same NY IP), robot | Nov 30, Dec 1, Dec 1, Dec 5, Dec 7, Dec 7: **0, 0, 0, 1, 0, 0** |
| Speed `@speedexpediacli` | Samsung, by hand, same app | Nov 17: 159 |
| Speed | Infinix, space 10, sing-box VPN (NY, then Virginia after a Dec 4 rebuild), robot | Nov 30: 25; Dec 4: 1, 0 |
| G2G `@gtwogchannelclips` | Nov 17: no robot job exists, most likely by hand via Phone mode (device not recorded). From Nov 18: Infinix, **user 0, no VPN**, Indonesian-region `trill` app, robot | Nov 17: **0**; Nov 18: **0**; 14-day rest; Dec 2-6: **77, 74, 91, 74** |
| vtubers | Infinix, space 11, VPN, robot, no warmup | 0, 0 (one was a duplicate) |

**Confirmed 2026-12-07:** the Super Proxy Play Store page says "Technically this is implemented by a local VPN
service". So the good Samsung posts were made with an Android VPN active (unless TikTok was excluded with the
app's split-tunnel option; then TikTok used the Indonesian IP. Either way, "VPN on the phone = 0 views" did not hold).

## 2. YouTube and Instagram (same phone, same spaces)
- YouTube from the phone in VPN spaces **works**: Timmy 88, 53, 1,100; Speed 249 (Dec 7, after a new moment).
- YouTube from the **laptop** on new channels **died or got 0-3**: Loud Lobby (Data API, 6 Shorts in 3 days) dead
  since Oct 25; Kai Everyday (3 Shorts on day 1) dead; G2G, Timmy and Speed laptop Studio Shorts on Nov 16 got 0-3
  (G2G posted 2 Shorts 3 minutes apart). We never tried the laptop on an old, healthy channel.
- Instagram in space 12 with VPN **works** for Timmy (123-164 per reel, after 9 warmup days). Speed IG is dead from
  the first reel (1 of 3 warmup days ran, 0 actions; warmed on Virginia, posted on New York).
- A 2-week rest, then max 1 phone post a day, brought back G2G YouTube (16 days), G2G TikTok (14) and Timmy
  YouTube (14). The same 13-day rest did **not** help Timmy or Speed TikTok in the VPN spaces.

## 3. Warmup (all on the laptop, Chameleon, same proxy as the account)
| Account | Days | Minutes | Likes / follows / comments | Result |
|---|---|---|---|---|
| G2G TikTok | 7 | 367 | 55 / 5 / 12 | works after rest (74-91) |
| Timmy TikTok | 3 | 117 | 39 / 19 / 12 | 2 good hand posts, then 0 |
| Speed TikTok | 3 | 141 | 44 / 21 / 13 | 1 good hand post, then 0 |
| Timmy Instagram | 9 | 308 | 25 likes, 22 saves, 4 follows | works |
| Speed Instagram | 1 of 3 | 58 | none | dead from reel 1 |

Every TikTok that got views (Samsung and G2G) was warmed **on the laptop**.

## 4. Flaws: why our data cannot carry a decision alone
1. **Tiny sample.** 3 good TikTok hand posts, 4 good G2G posts, about 13 dead robot posts. One account per setup.
2. **Many things changed at once** between the good and the dead TikTok posts: device (Samsung to Infinix),
   Android user (owner to secondary), VPN app (Super Proxy to sing-box), login history (one login to 15-27 login
   jobs with 6-8 CAPTCHAs), a 13-day silence, robot input (old adb/u2 input until Dec 5), upload flow, and the
   loss of the new-account first push (the Samsung posts were posts 1-3). See the 13 factors in
   `docs/research/tiktok-outcome-evidence.md`.
3. **Our own mistakes are in the data:** login storms, Speed's IP flip (Virginia, New York, Virginia), a failed
   Instagram warmup that still graduated, duplicate posts (Speed Nov 30, vtubers, Timmy 2 TikToks on Dec 7),
   `profile_setup` failed 14 of 22 times. So the data shows a broken setup, not a clean test of any one factor.
4. **View reads are poor.** `views_24h` is empty for most rows; counts were read once, at different post ages.
   Instagram views cannot be read with yt-dlp (likes only).
5. **The Samsung setup is partly unknown:** split-tunnel settings in Super Proxy, and whether mobile data was on.
6. **Content differs.** Speed's Expedia moments were posted by many clippers ("first uploader wins"); G2G is a
   less crowded channel. vtubers had no warmup.

## 5. What our data CAN say (single causes it rules out)
| Claim | Why our data weakens it |
|---|---|
| An Android VPN on the phone alone gives TikTok 0 views | Samsung good posts ran through Super Proxy, a local VPN service. Speed's first robot post in a VPN space got 25. |
| One poisoned phone ID (Widevine) killed every TikTok on the Infinix | G2G on the same phone, same chip, got 74-91 while Timmy and Speed were at 0. |
| A non-US SIM or radio leak alone gives 0 | The Samsung had an Indonesian SIM in and got 134-159. |
| Laptop warmup hurts TikTok | All 3 TikToks that ever got views were warmed only on the laptop. |
| The old robot input (adb/u2) alone gives TikTok 0 | G2G got 74-91 on Dec 2-6 with the old input and uiautomator2 in user 0 (the InputDriver commits are all dated Dec 7). |
| A laptop upload is fine for a NEW YouTube channel | Every laptop Short on a new channel got 0-3 or killed the channel. |

What our data **supports** (weakly): TikTok in the secondary-user VPN spaces did worse than TikTok in user 0
without a VPN, and a rest did not fix it there. But that compares spaces+VPN+login storm+device move against
none of those, so it cannot say which part did it.
