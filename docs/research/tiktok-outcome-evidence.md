# Outcome evidence for the signal matrix: what may have cost TikTok its views (2026-12-07)

`docs/research/signal-matrix.md` lists what the apps CAN read. This file compares the setups that got views with
the ones that did not. Data: every post of the test batch, public view counts read on 2026-12-07
(`../ClipMaker/docs/account-status-2026-12-07.md`); Samsung facts from the user and from the Nov 15-17 ClipMaker chat.
**Many things changed at the same time. Expect several causes that add up, not one.**

## The comparison
| Where the post came from | TikTok | YouTube | Instagram |
|---|---|---|---|
| User's Samsung S25+, by hand via Phone mode, Super Proxy app (Android VPN) on `us-ps-2-newyork` 65.195.107.138, Indonesian SIM in (Nov 16-17) | Timmy 140, 134; Speed 159 | - | - |
| Infinix, user 0, no VPN, `trill` app (G2G, robot) | 0, 0 first; 74-91 after a 2-week rest | 100-1,100 | - |
| Infinix, secondary users 10/11/12, sing-box VPN (robot) | 25, then 0-1 on all 10 later posts | Timmy 88, 53, 1,100; Speed 249 (Dec 7) | Timmy 123-164; Speed 0 |

## Every difference between the good Samsung posts and the dead robot TikTok posts
Verdict words: **weakened** = a working setup also had it, so it cannot be the whole cause (it can still add);
**open** = only the dead setup has it.

| # | Factor | Samsung (good) | Infinix space (dead) | Verdict |
|---|---|---|---|---|
| 1 | Exit IP | New York 65.195.107.138 | Timmy: the same New York IP. Speed: New York, then Virginia after the Dec 4 rebuild | Weakened for Timmy; can add for Speed |
| 2 | VPN app on the device (`tun0`, `Use-Vpn: 1`) | yes (Super Proxy) | yes (sing-box) | Weakened |
| 3 | SIM | Indonesian SIM (carrier country ID, IP US) | no SIM at all | Open: "no SIM" may look like a farm phone; a country mismatch did not kill the Samsung |
| 4 | Device | flagship Samsung, years of real use, no adb | new budget Infinix, adb + developer mode on, ID OEM tags, flat on a desk, charging | Open (G2G works on the same Infinix, but in user 0 and ID context) |
| 5 | Android user | owner user | secondary user 10/11/12 | Open |
| 6 | Login history | one login (as far as we know) | space 10: 27 login jobs, 11 failed, 8 CAPTCHA; space 12: 15 jobs, 6 CAPTCHA | Open, strong suspect |
| 7 | Device change | first device that posted | the account moved from the Samsung to a second device | Open |
| 8 | Input method | real finger, real keyboard | robot taps, uiautomator, AdbKeyboard; the humanizer and uhid touch only came Dec 5-6 | Open: every dead post before Dec 5 used the old robot input |
| 9 | Upload file and flow | file from the Phone mode link | `DCIM/Robot/robot-*.mp4`, robot caption typing, engage swipes right after Post, app switches during the upload | Open |
| 10 | Pace and gap | 1 post, right after warmup | 13 days of silence, then daily; Speed 2 TikToks on Dec 4 | Open (adds) |
| 11 | Content | Timmy Twitch clips; Speed Expedia | the same kinds of clips | Weakened for Timmy; adds for Speed (Expedia moments are copied by many clippers) |
| 12 | Duplicates | none | Speed: one post twice on Nov 30 (copy made private); vtubers: one post twice | Adds for Speed and vtubers |
| 13 | New-account boost | first 2 posts of a new account | posts 3+ | Open: TikTok gives new accounts a first test push; the drop may partly be the account losing that push |

## What the next batch should do (covers all open factors, not one)
- One clean login per account, max 2 tries a day, stop on a CAPTCHA (6). Never move a TikTok account between devices (7).
- Run the robot only with the new input stack (humanizer, uhid touch) for TikTok (8). Upload from a normal-looking
  file name and folder; no engage swipes and no app switches until the upload finishes (9).
- First post on day 3, then a steady 1 a day; no long gap (10). Twitch moments that few others posted (11). No duplicates (12).
- The next batch's TikTok accounts go in the spaces as planned (the user's decision, 2026-12-07). They ARE the test:
  1. Brand 1's TikTok gets every fix above (and the warmup fixes below) from day 1.
  2. Judge it on its first 3 posts (24 h views each). All 3 above 5 = the space setup works; keep going.
  3. All 3 at 0-5 = the space itself costs TikTok views. Then stop TikTok posts in the spaces, and move the next
     brand's TikTok to the owner user of the old phone (same fixes) to confirm. YouTube and Instagram are not affected.

## Warmup findings (laptop Chameleon warmup, from `warmup_sessions` and `engagement_ledger`)
| Account | Warmup days | Minutes | Likes / follows / comments | Result |
|---|---|---|---|---|
| G2G TikTok | 7 | 367 | 55 / 5 / 12 | works (74-91) |
| Timmy TikTok | 3 | 117 | 39 / 19 / 12 | 2 good hand posts, then dead |
| Speed TikTok | 3 | 141 | 44 / 21 / 13 | 1 good hand post, then dead |
| Timmy Instagram | 9 | 308 | 25 likes, 22 saves, 4 follows | works |
| Speed Instagram | 1 of 3 (day 2 crashed, day 3 never ran) | 58 | nothing | dead from the first reel |
| G2G / Timmy / Speed YouTube | 3-7 | 126-221 | 18-19 likes, 6-7 subs | G2G, Timmy work; Speed dead (content) |
- The posting device never saw the warmup: each account's first mobile login came 1-2 weeks after warmup, on a new
  device, and ran into the CAPTCHA storm. Fix: one login on the Infinix space at the start of warmup, and the last
  warmup day plus the light days 4-7 on the phone (the phone warmup exists since Dec 5).
- TikTok accounts with 3 days and about 20 follows and 12 comments in those 3 days died; G2G with 7 days and 5 follows
  works. New-account follow and comment bursts are a spam signal. Fix: no comments on days 1-2, max 5 follows a day.
- A warmup that failed (Speed Instagram) still graduated. Fix: the gate checks every day's actions (rule 7/8).
- `profile_setup` failed 14 of 22 times: many accounts posted without a full profile (rule 9).
- Speed warmed up on Virginia and posted on New York, then Virginia again (rule 2).
