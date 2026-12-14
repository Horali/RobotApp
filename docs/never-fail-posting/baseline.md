# [NFP] Baseline: how posting fails today (2026-12-13)

Written first, before any fix. Three measures exist now (each one is a command):

| Measure | Command | What it proves |
|---|---|---|
| Failure catalogue | `python tools/nfp_catalogue.py` | Every `failed_before_post` / `unsure_after_post` in the journal, grouped by root cause, with the log lines |
| Replay suite | `python -m robotapp.nfp.replay` | One fake-phone test per failure class: PASS or FAIL per class |
| Live bench | `python -m robotapp.nfp.bench --template docs/never-fail-posting/vtubers_template.json --n 30` | N dry-run sittings on the real phone (vtubers, space 11), 3 platforms each, plus a link-read probe |

What does **not** count (the goal's rules, kept): retries that hide a failure, deleting or skipping tests, a smaller test set,
marking UNSURE as success, a link that is not this post's own link. The bench enforces the last one: a platform run passes only
if the dry run reached the last screen **and** the link probe read a link of that platform that is the account's own newest post.

## 1. The past (journal 2026-11-18 to 2026-12-13)

`data/robot.db` journal: 78 `post_pressed`, 97 `failed_before_post`, 42 `unsure_after_post` (YT 9, IG 14, TT 19).
All 139 failure rows fall into 16 root-cause classes (full table with log evidence: `baseline-table.md`).

| Class | n | Where | Root cause (short) |
|---|---|---|---|
| `yt_screen_wait` | 28 | YT | a YouTube screen did not show in time (drafts, trim, picker, popups) |
| `tt_screen_wait` | 18 | TT | a TikTok screen did not show in time (feed taken for the editor, draft dialogs) |
| `home_not_reached` | 16 | all | the app did not reach the feed in 90 s (cold start, popup, dark screen, VPN) |
| `signed_out` | 12 | all | the account was signed out / unreadable (needs the owner) |
| `ig_link_menu` | 11 | IG | the Reel menu was not found after posting |
| `tt_post_unconfirmed` | 10 | TT | Post pressed, upload overlay never finished |
| `tt_link_profile` | 9 | TT | the profile / newest video was not on screen when the read began |
| `ig_create_missing` | 7 | IG | the create entry was not on the home page |
| `yt_link_share_sheet` | 7 | YT | the share sheet never opened after the Share tap |
| `ig_caption_field` | 6 | IG | the caption field was not on the share screen |
| `g2g_check` | 4 | TT, YT | the G2G brand check refused (by design) |
| `ig_share_unconfirmed` | 3 | IG | Share pressed, the upload never left the phone (VPN died) |
| `tt_gallery_length` | 3 | TT | gallery tile length did not match the clip (guard) |
| `yt_upload_unconfirmed` | 2 | YT | Upload pressed, wait hit its cap |
| `ig_pre_post_other` | 2 | IG | a pre-post step did not reach its screen |
| `transport_offline` | 1 | YT | adb dropped |

Trend (journal per day, last 3 days): 12-11 8 pressed, 0 unsure, 0 failed; 12-12 7 pressed, 1 unsure, 2 failed; 12-13 11 pressed,
3 unsure, 4 failed. The old classes (Nov) are mostly fixed; what is left is concentrated in the **link read** and the **post-press wait**,
which a dry run never reaches. That is why the bench adds a link probe: the old dry-run measure was blind to the step that fails most.

## 2. The live baseline (real phone, vtubers, space 11, 2026-12-13 15:10-16:00 WIB)

Bench sitting 0 (dry run only, the old measure): YT, IG, TT all reached the last screen. **14.5 min** for the sitting.

| Where the 14.5 min went | s |
|---|---|
| VPN check + space entry | ~35 |
| push the 46.8 MB clip over Wi-Fi adb | 76 |
| YouTube steps (7) | ~70 |
| cooling between posts (phone >= 39.2 C, leaves the space, VPN dies and is rebuilt) | ~245 + ~300 |
| Instagram steps (6) | ~65 |
| TikTok steps (8) | ~55 |

Bench sitting 1 (same + link probe): **19.5 min**, and the probe, the new measure, shows what the dry run hid:

| Platform | Probe result (before any fix) | Real cause |
|---|---|---|
| YouTube | no link read, no error | not reproduced standalone (2/2 ok); see report for the in-sitting cause |
| Instagram | `the Reel's menu (...) is not on screen`; a later run **saved the PROFILE link** (`instagram.com/horalixscripts8`) as the post link | the caption's "more" was tapped as the Reel menu; then `Options -> Share profile -> Copy link` on the profile page. `url_matches_platform` accepted any instagram.com path |
| TikTok | read `https://www.tiktok.com/t/ZPFL3Yq3G/`, which is a video of **@cortis_bighit** (a stranger), not the account's own | a failed tile tap (the Drafts tile) + Back landed on the For You feed; the next tile tap hit a feed video, and the feed also has a "Share video" arrow, so the page counted as a video page |
| TikTok (same run) | the match check failed even for the right video | TikTok gives a **new short code** at every "Copy link"; link keys never compare equal |
| IG, after the standalone probes | `Instagram did not reach its home screen in 90 s` x2 | the screen was off (the probe tool had not woken it); the dump shows lock-screen notifications. The posters never woke a dark screen |

Two of these (IG profile link, TikTok stranger video) would have been recorded as the post's link in a real run with no error: the
worst kind of failure, a wrong answer that looks right.

## 3. Targets

| # | Target | Baseline | Status file |
|---|---|---|---|
| 1 | 100% of failure classes have a replay test, all pass | 16 classes, 0 mapped before this work | `report.md` |
| 2 | 30 live dry-run sittings in a row, 90 platform runs, 0 failures (link probe on) | 0 of 3 platform runs pass the probe | `report.md` |
| 3 | 3 real posts per platform on vtubers (9), one press each, own link saved | n/a | `report.md` |
| 4 | Time per sitting 50% lower than baseline, no loss on target 2 | 14.5 min (no probe) / 19.5 min (probe) | `report.md` |
