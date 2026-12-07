# Morning run 2026-12-08: preparation notes

Prepared 02:55-04:10 WIB by Claude (Opus), while the owner slept. Nothing was posted by hand.
No safety gate or switch was changed. `data/phone_robot.json` was not touched.

## What is queued (8 posts, phone mode, robot)
| Brand | Platform | Clip | Expected |
|---|---|---|---|
| Speed Expedia | YouTube | `Kyv61l2vF6M|305` "Speed called the Expedia winners LIVE" | Opens about 06:51 WIB (23 h 30 after the Dec 7 post) |
| Speed Expedia | Instagram | `Kyv61l2vF6M|305` | **Held by the warmup-days gate** (day 2 open since Nov 16). Will not post. |
| Speed Expedia | TikTok | `Kyv61l2vF6M|304` (never live on TikTok: checked the profile) | The robot first reads the Dec 4 post (0 views). The 0-5 rule will probably rest the account. |
| G2G | YouTube | `ZFmz5r6hGmc|201` "G2G Channel's bet hits as the ref lets a beatdown go too long" | Opens about 07:55 WIB |
| G2G | TikTok | `ZFmz5r6hGmc|201` | Opens about 08:02 WIB |
| Timmy | YouTube | `twitch_2945411829|13` "Timmy runs out of resources and falls to his doom" | Opens about 08:49 WIB |
| Timmy | Instagram | `twitch_2945411829|13` | Opens about 08:07 WIB (sits with the other Timmy posts) |
| Timmy | TikTok | `twitch_2945411829|13` | Opens about 08:49 WIB |

Realistic result: 6 of 8 can post. Speed Instagram and probably Speed TikTok are stopped by safety gates, on purpose.
Timmy's sitting starts about 08:49 WIB and must end by 09:55 WIB, so it has little spare time.

## Choices made without the owner
- **Timmy:** accepted draft `twitch_2945411829|13` (judge score 6, 64 s, newest Timmy VOD). No Timmy clip was free.
- **G2G:** no free clip. Ran two new G2G YouTube streams: `We7W-F4D19E` (boxing, 1 kept moment, score 5)
  and `ZFmz5r6hGmc` (UFC, 1 kept moment, score 7). Accepted and queued the UFC one: clearer reaction and captions.
  The boxing clip `We7W-F4D19E|20` stays in Review (its top crop shows the chest, not the face).
- **Speed:** the campaign allows only footage after 2:56:29 of the Nov 6 stream. Every judged moment there is now used.
  New Speed clips need overlapping moments (`#212`, `#227`) or a new campaign.
- Titles and captions copy the format of earlier posts for each brand.
- Timmy's campaign is paused, so the Content Rewards submit will fail again (the posts still go up).

## Problems seen
- Two G2G renders failed in the app with a Remotion streaming error (`make-streamer.js:168`). The same render
  worked when run by hand, and the third app retry worked. Cause unknown; it looks random.
- `ZFmz5r6hGmc` detect printed many yt-dlp "Requested format is not available" lines, but the job finished.
- The phone at 04:00: connected over Wi-Fi (`192.168.1.52:38763`, now in `.env`), 81 % battery, unplugged, 34.4 °C.
