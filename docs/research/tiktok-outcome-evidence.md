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
- Keep TikTok out of secondary users until a test passes (5); YouTube and Instagram are fine there.
- Test by the robot, no hand work: one fresh TikTok account in the owner user of the old phone, with the rules above.
  Views > 5 = the setup works; then move one variable at a time (secondary user, no SIM) to find the costly ones.
