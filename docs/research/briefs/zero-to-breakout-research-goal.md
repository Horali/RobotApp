# Neon research goal: why do "dead" accounts suddenly break out?

Written 2026-12-08 by Opus (Claude) for Neon. Paste everything below the line into a new Neon thread.

---

Use the research-neon skill. Find out why our YouTube channels came back from weeks of 0-5 views with sudden ~1,100-1,600-view Shorts, while our TikTok accounts in VPN spaces never came back. Write what you find to `docs/research/zero-to-breakout-2026.md` in `C:\Users\child\PROJECTS\RobotApp`.

## How to work
You have the Ultra plan and no deadline. Use as many subagents as you want. Plan the research your own way.

The owner suggests Chinese communities first, for a reason: Chinese creators and account-farm operators (出海, 搬运, 矩阵号) share hands-on detail openly, and they run many accounts at scale like we do. English communities are saturated and their deep forums are hard to search, and few English posters run account farms. YouTube is blocked in mainland China, so Shorts talk there may be thinner than TikTok talk; follow the evidence wherever it is.

## Our data (every post, views read 2026-12-08)
YouTube (all posted from an Android phone by a robot, except the first 1-2 per channel from a laptop):
| Channel | Before | After a ~14-21 day rest, then max 1 post a day |
|---|---|---|
| G2G | 3, 0 | 26, 100, **1,179**, 39, 34 |
| Timmy | 1 | 88, 53, **1,111**, 5, 231 |
| Speed | 0 | 1, 5, 1, **1,596** (249 at 2 h) |

TikTok:
| Account | Setup | History |
|---|---|---|
| G2G | phone owner user, no VPN, Indonesian TikTok app | 0, 0, rest, 77, 74, 93 |
| Timmy | phone user 12, on-device US VPN | 140, 134 (hand posts from the owner's own Samsung), then 0, 0, 1, 0, 0, 0 from the robot phone |
| Speed | phone user 10, on-device US VPN | 25, then 1, 0, 0 |

Instagram (views read from the profile grid on the laptop, 2026-12-10):
| Account | Setup | History |
|---|---|---|
| Speed | phone user 10, on-device US VPN, never rested | 0, 0, 0, 0 (Nov 30 - Dec 5), then **125** (Dec 7), **93 in the first 3 h** (Dec 10) |

Other Instagram accounts: only likes were read so far (0-3 per reel).

Notes:
- The robot phone is an Infinix with no SIM, multi-user spaces, and had many failed login attempts with CAPTCHAs in spaces 10 and 12.
- Speed's early clips were the most-copied moments of one stream. The 1,596 Short used a less-clipped part.
- After each YouTube breakout, the next Shorts dropped back down.

## The open disagreement
- The owner thinks the accounts were shadow-banned, so clips did not matter until the ban lifted.
- Opus thinks YouTube low trust is not on/off, and that each Short is still judged on its own, so a fresh clip can break out while copied ones stay at 0.
Neither has proof. Do not favour either view because of who holds it.

## Keep to these limits
- Research only: no changes to code, configs, the phone or any account.
- Public pages only: no logins with the owner's accounts, no paid groups, no downloads of tools or APKs from forums, no Discord exports with the owner's main account.
- Short quotes only, with links. No forum or Discord usernames in repo files.
- Say how strong each piece of evidence is (official, repeated by many operators, or one person), and how old it is.

## Done
The report explains what most likely happened and how sure you are. It also says what our system should do differently on each platform, and gives a few cheap tests we can run to check it. Then add one line for this task to `HANDOFF.md` "Active tasks" and commit by path (never `git add -A`, stash, reset or force-push; other sessions share this tree).
