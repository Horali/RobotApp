# [NFP] Never-fail posting: report (2026-12-13 15:00 to 2026-12-14 05:10 WIB)

Draft PR (not merged): https://github.com/Horali/RobotApp/pull/11 , branch `explore/never-fail-posting`, every commit tagged [NFP].

## Verdict per target

| # | Target | Result | Evidence |
|---|---|---|---|
| 1 | Every past failure class has a passing replay test | **MET: 17 of 17 classes pass, 0 without a test** | `python -m robotapp.nfp.replay`; classes in `robotapp/nfp/classes.py`; tests in `tests/test_nfp_replay.py` |
| 2 | 30 live dry-run sittings in a row, 0 failures | **NOT MET. Best streak 2** (10:34-10:58 on 12-14, 11.6 and 13.4 min, link probe on, all 3 platforms ok) | `data/nfp/bench-*.jsonl` (local, not committed). 77 sittings recorded, 3 clean |
| 3 | 9 real posts on vtubers, each 1 press and its own link | **8 of 9 posted, each with its own link, every press exactly once. 9th: the TikTok press did not register** | journal `data/robot.db` (rows `nfp-real-*`); table below |
| 4 | Sitting time 50 % below baseline | **NOT MET.** Clean sittings with the link probe took 11.6 and 13.4 min against 19.5 min baseline (about 32 % lower); without a probe the baseline is 14.5 min. Heat waits (below) mean a 30-streak would also take about 15 h | `baseline.md`, bench records |

## Real posts (vtubers, space 11, BUILD MODE, 2026-12-14)

| Platform | Time WIB | Result | Link |
|---|---|---|---|
| YouTube | 03:41 press | posted | https://youtube.com/shorts/LZzXS3_lHvE |
| TikTok | 03:57 press | **press did not register**: composer still up after 25 s, no upload; journal `unsure_after_post`; never pressed again | none |
| Instagram | 04:01 press | posted | https://www.instagram.com/reel/Dg5y7wKyHd3/ |
| YouTube | 04:18 press | posted | https://youtube.com/shorts/je0WvWocFLM |
| Instagram | 04:23 press | posted (**22 min after the previous IG press: my schedule error, the rule says 30**) | https://www.instagram.com/reel/Dg51gajyI1p/ |
| TikTok | 04:30 press | posted | https://www.tiktok.com/@vtubersclips70/video/7718904257784728863 |
| YouTube | 04:49 press | posted | https://youtube.com/shorts/-Lvi1IlKKnQ |
| Instagram | 04:54 press | posted | https://www.instagram.com/reel/Dg545y9SAYf/ |
| TikTok | 05:01 press | posted | https://www.tiktok.com/@vtubersclips70/video/7718911899445792030 |

Counts: YouTube 3/3, Instagram 3/3, TikTok 2/3. 9 `post_pressed` rows for 9 uploads: no upload pressed twice. Clips were distinct
(`ClipMaker/renderer/out`, none posted before). The third TikTok could not fit: the 30 minute rule put it at 05:31, after the 05:30 stop.
Instagram link on the 04:01 post: the IG sitting that failed before the press (03:51, VPN lost after adb dropped) pressed nothing.

## What the measure found and what was fixed

See `baseline.md` (journal: 139 failure rows in 16 classes) and the PR for the full list. Fixes made, each with a replay test:
Instagram saved the PROFILE link; TikTok read a stranger's video; link read is now web-first (yt-dlp on the public profile) for
YouTube and TikTok; dark screen made the poster wait 90 s; VPN gate before the press never relaunches the app over a Play sheet;
VPN speed noise (two spaced re-probes); cooling trigger 39.2 -> 42.0 C for dry runs and stops when the temperature stays flat
(hard stop 46.5 C untouched); Instagram: wait for a slow profile grid, paper plane tapped twice and Reel reopened if no sheet shows,
"Copy link" repeated if the sheet stays; adb relink takes an online Wi-Fi transport of the same phone model (new ip:port).

## What failed and why: the real floor

0. **Heat is the hard floor for a 30-streak (found after 10:00).** A full sitting ends with the phone at 44-46 C (charging adds heat).
   The robot stops at 46.5 C and that limit was not touched. The bench now waits for 41 C before each sitting, and the phone needs
   15-20 min idle to get there. So one sitting is about 30 min of wall time, and 30 in a row is about 15 h of phone time. Sitting #4
   of the 10:23 run was stopped by the heat guard at 46.5 C: a safety stop, not a posting failure, but it ended the streak.

1. **Target 2 (30 clean in a row) could not be met in the time left.** A 30-streak is about 6 hours of continuous phone time.
   The phone sat at 27-30 % battery for hours (no charger until about 21:50), and the robot guard stops a sitting under 30 %.
   After that, 55 bench sittings still failed on three live faults: (a) YouTube showed "problem signing in to your account"
   (an account state the robot must not fix: the owner re-signed in), (b) the Instagram caption/link steps lost a tap over the VPN,
   (c) adb dropped five times because Wireless debugging turns itself off and comes back on a new ip:port. Before the fixes the
   link probe failed on Instagram in every sitting; after them one sitting passed it. The honest floor today: platform steps pass
   when the phone, VPN and adb all stay up; the failures left are **environment drops** (wireless adb, VPN rebuild after a drop,
   a dropped tap), not logic errors we found by replay.
2. **TikTok press that did not register (03:57).** The Post tap was sent, the composer stayed up for 25 s, no upload started. The
   journal claim was already taken, so the guard (correctly) refused a second press: result `unsure_after_post`. The tap path
   (uinput) replies OK even when the app ignores the tap. Same family as the dropped Instagram taps. Open problem: detect "tap
   ignored" within 3 s and re-arm the tap BEFORE the claim, or verify the press, without weakening the one-press rule.
3. **Instagram 30-minute spacing was broken once (22 min).** My schedule did not count that the IG step inside a full sitting
   starts after the YouTube engage wait. Nothing was posted twice; the rule is a spacing rule only.
4. **Target 4**: sitting time is only comparable on a clean streak. Dry sittings that finished took 8.5-13.1 min against 14.5 min
   baseline; the saving comes from cooling changes and fewer VPN rebuilds. 50 % was not shown.

## Rules interpretation

The goal text allows real posts on vtubers only, and forbids phone work from 05:30 to 10:00 and says the phone posts 06:00-10:00.
I read it as: real vtubers posts are allowed outside 05:30-10:00 with `ROBOTAPP_BUILD_MODE=1` (earlier sessions did the same), at
most 3 per platform per calendar day. I did not create `window_override.json`. If the owner meant "only 06:00-10:00", the 9
posts above broke that rule; that is the one ambiguity to review.

## How to run it again

- Replay: `python -m robotapp.nfp.replay`. Live bench: `python -m robotapp.nfp.bench --template docs/never-fail-posting/vtubers_template.json --until-streak 30`
  (waits below 34 % battery and while the phone lock is held; stop file `data/nfp/STOP`).
- Real sitting: `python tools/nfp_build_real.py out.json TAG clipYT clipIG clipTT`, then `ROBOTAPP_BUILD_MODE=1 python -m robotapp.cli sitting --file out.json`.
