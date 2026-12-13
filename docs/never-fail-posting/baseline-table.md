139 rows: 97 failed_before_post, 42 unsure_after_post

| class | n | platform | first | last | status |
|---|---|---|---|---|---|
| `yt_screen_wait` | 28 | yo | 2026-11-21 | 2026-12-10 | fixed-unproven |
| `tt_screen_wait` | 18 | ti | 2026-11-18 | 2026-12-12 | fixed-unproven |
| `home_not_reached` | 16 | in,ti,yo | 2026-11-20 | 2026-12-13 | fixed-unproven |
| `signed_out` | 12 | in,ti,yo | 2026-11-21 | 2026-12-13 | environment |
| `ig_link_menu` | 11 | in | 2026-11-21 | 2026-12-10 | fixed-unproven |
| `tt_post_unconfirmed` | 10 | ti | 2026-11-21 | 2026-12-10 | guarded |
| `tt_link_profile` | 9 | ti | 2026-11-18 | 2026-12-12 | fixed-unproven |
| `ig_create_missing` | 7 | in | 2026-11-20 | 2026-12-01 | fixed-unproven |
| `yt_link_share_sheet` | 7 | yo | 2026-11-23 | 2026-12-13 | fixed-unproven |
| `ig_caption_field` | 6 | in | 2026-11-30 | 2026-12-05 | fixed-unproven |
| `g2g_check` | 4 | ti,yo | 2026-12-02 | 2026-12-04 | guarded |
| `ig_share_unconfirmed` | 3 | in | 2026-11-21 | 2026-12-13 | fixed-unproven |
| `tt_gallery_length` | 3 | ti | 2026-12-03 | 2026-12-07 | guarded |
| `yt_upload_unconfirmed` | 2 | yo | 2026-12-02 | 2026-12-10 | guarded |
| `ig_pre_post_other` | 2 | in | 2026-12-07 | 2026-12-07 | fixed-unproven |
| `transport_offline` | 1 | yo | 2026-12-01 | 2026-12-01 | environment |

### `yt_screen_wait` (28)

- Root cause: A YouTube screen did not appear in the time (drafts, trim, picker, gallery, popups).
- Fix / guard: Draft picker, trim and popup handlers.

- journal #232 youtube failed_before_post 2026-12-10T06:22:20: `step 'title' (pre_post) failed: UiObjectNotFoundError: {'code': -32002, 'data': 'Selector [focused=True]', 'method': 'wait'}`
  - log: `06:22:20 WARNING youtube: failed before Upload: step 'title' (pre_post) failed: UiObjectNotFoundError: {'code': -32002, 'data': 'Selector [focused=True]', 'method': 'wait'}`
- journal #233 youtube failed_before_post 2026-12-10T06:41:48: `step 'title' (pre_post) failed: UiObjectNotFoundError: {'code': -32002, 'data': 'Selector [focused=True]', 'method': 'wait'}`
  - log: `06:41:48 WARNING youtube: failed before Upload: step 'title' (pre_post) failed: UiObjectNotFoundError: {'code': -32002, 'data': 'Selector [focused=True]', 'method': 'wait'}`

### `tt_screen_wait` (18)

- Root cause: A TikTok screen did not appear in the time.
- Fix / guard: Screen signatures.

- journal #260 tiktok failed_before_post 2026-12-12T07:36:29: `step 'editor' (pre_post) failed: RuntimeError: the 'Next' button is not on screen`
  - log: `07:35:19 WARNING tiktok: left the app (mCurrentFocus=Window{6463ab5 u0 com.transsion.XOSLauncher/com.android.quickstep.src.com.android.laun): going back`
  - log: `07:35:24 WARNING tiktok: left the app (mCurrentFocus=Window{6463ab5 u0 com.transsion.XOSLauncher/com.android.quickstep.src.com.android.laun): going back`
  - log: `07:36:29 WARNING tiktok: failed before Post: step 'editor' (pre_post) failed: RuntimeError: the 'Next' button is not on screen`
- journal #261 tiktok failed_before_post 2026-12-12T07:48:16: `step 'editor' (pre_post) failed: RuntimeError: the 'Next' button is not on screen`
  - log: `07:47:06 WARNING tiktok: left the app (mCurrentFocus=Window{6463ab5 u0 com.transsion.XOSLauncher/com.android.quickstep.src.com.android.laun): going back`
  - log: `07:47:11 WARNING tiktok: left the app (mCurrentFocus=Window{6463ab5 u0 com.transsion.XOSLauncher/com.android.quickstep.src.com.android.laun): going back`
  - log: `07:48:16 WARNING tiktok: failed before Post: step 'editor' (pre_post) failed: RuntimeError: the 'Next' button is not on screen`

### `home_not_reached` (16)

- Root cause: The app did not reach the feed in the time limit (cold start, popup, VPN).
- Fix / guard: Popup table + restart-from-open.

- journal #270 tiktok failed_before_post 2026-12-13T04:03:22: `step 'open app' (pre_post) failed: ScreenTimeout: TikTok did not reach its home screen in 90 s`
  - log: `04:03:22 WARNING tiktok: failed before Post: step 'open app' (pre_post) failed: ScreenTimeout: TikTok did not reach its home screen in 90 s`
- journal #274 tiktok failed_before_post 2026-12-13T04:54:17: `step 'open app' (pre_post) failed: ScreenTimeout: TikTok did not reach its home screen in 90 s`
  - log: `04:54:17 WARNING tiktok: failed before Post: step 'open app' (pre_post) failed: ScreenTimeout: TikTok did not reach its home screen in 90 s`

### `signed_out` (12)

- Root cause: The app showed a signed-out or unreadable account page.
- Fix / guard: Stops the post (needs human).

- journal #269 youtube failed_before_post 2026-12-13T03:55:24: `YouTube shows no account name (not signed in?)`
  - log: `03:55:24 WARNING youtube: failed before Upload: YouTube shows no account name (not signed in?)`
- journal #273 youtube failed_before_post 2026-12-13T04:47:10: `YouTube shows no account name (not signed in?)`
  - log: `04:47:10 WARNING youtube: failed before Upload: YouTube shows no account name (not signed in?)`

### `ig_link_menu` (11)

- Root cause: The profile grid / Reel menu was not proven before the tap, or the Reel was still processing.
- Fix / guard: Link read through the Reel's own menu with page proofs.

- journal #214 instagram unsure_after_post 2026-12-07T07:30:50: `posted, link not readable: 'Profile' is not on screen`
  - log: `07:30:14 WARNING instagram: posted, link not readable: 'Profile' is not on screen`
  - log: `07:30:50 WARNING instagram: posted, link not readable: 'Profile' is not on screen`
- journal #236 instagram unsure_after_post 2026-12-10T06:51:27: `posted, link not readable: 'Profile' is not on screen`
  - log: `06:48:10 WARNING instagram: posted, link not readable: 'Profile' is not on screen`
  - log: `06:50:50 WARNING instagram: posted, link not readable: 'Profile' is not on screen`
  - log: `06:51:27 WARNING instagram: posted, link not readable: 'Profile' is not on screen`

### `tt_post_unconfirmed` (10)

- Root cause: Post pressed; the upload overlay did not finish within the cap, or the press published nothing.
- Fix / guard: Upload watch + profile check before UNSURE.

- journal #172 tiktok unsure_after_post 2026-12-05T08:07:51: `post pressed, upload not confirmed: step 'wait for upload' (post_press) failed: RuntimeError: the upload overlay did not finish`
- journal #242 tiktok unsure_after_post 2026-12-10T08:19:06: `post pressed, upload not confirmed: step 'wait for upload' (post_press) failed: RuntimeError: the upload wait hit its hard cap after 1201s`
  - log: `08:19:06 WARNING tiktok: upload wait hit hard cap after 1201s; stopping`

### `tt_link_profile` (9)

- Root cause: The profile page or the newest video was not on screen when the read began.
- Fix / guard: `_open_profile` calls `_back_to_feed` first.

- journal #209 tiktok unsure_after_post 2026-12-07T07:03:01: `posted, link not readable`
  - log: `07:00:12 WARNING youtube: failed before Upload: step 'next' (pre_post) failed: ScreenTimeout: the YouTube details screen did not appear in 120 s`
  - log: `07:01:00 WARNING tiktok: non-ASCII characters dropped from the caption (the field mangles them)`
  - log: `07:03:01 WARNING tiktok link by paste: no link on screen: ['7:03 PM|7:03 PM', '|Android System notification: Wireless debugging connected', '|System UI notification: Charge completed', '|TikTok notification: Uploading...', '|sing-`
- journal #266 tiktok unsure_after_post 2026-12-12T08:29:33: `posted, link not readable: step 'read link' (post_press) failed: RuntimeError: 'Profile' is not on screen`
  - log: `08:28:24 WARNING self-heal: dismissed system popup (android_perm_media: while using the app) [screen="crumbl cookies of week clear search field more allow tiktok to access this device's location? precise approximate while using th`
  - log: `08:29:33 WARNING tiktok: posted, link not readable: step 'read link' (post_press) failed: RuntimeError: 'Profile' is not on screen`

### `ig_create_missing` (7)

- Root cause: The create entry was not on the home page.
- Fix / guard: Home proof + restart.

- journal #92 instagram failed_before_post 2026-12-01T02:40:45: `the create action opened neither a REEL tab nor the post picker`
  - log: `02:40:45 WARNING instagram: failed before Share: the create action opened neither a REEL tab nor the post picker`
- journal #93 instagram failed_before_post 2026-12-01T02:46:15: `the create action opened neither a REEL tab nor the post picker`
  - log: `02:46:15 WARNING instagram: failed before Share: the create action opened neither a REEL tab nor the post picker`

### `yt_link_share_sheet` (7)

- Root cause: The link read acted on a page it had not proven (menu still open or gone; Share tap lost on the sliding sheet; retry assumed the You page).
- Fix / guard: `_open_share_sheet` re-reads, 3 tries; `_reach_channel_page` proves the page first (f2a78d2).

- journal #287 youtube unsure_after_post 2026-12-13T07:19:21: `posted, link not readable: step 'read link' (post_press) failed: ScreenTimeout: waited 20s for 'share sheet'; on screen: 261, 7:15 AM, 8 videos, Analytics, Android System notification: USB debugging c`
  - log: `07:19:21 WARNING youtube: link retry after engage failed: step 'read link retry' (post_press) failed: RuntimeError: the You page has no 'View channel' / 'Your videos' entry`
- journal #292 youtube unsure_after_post 2026-12-13T08:04:10: `posted, link not readable: step 'read link' (post_press) failed: ScreenTimeout: waited 20s for 'share sheet'; on screen: 233, 4 subscribers, 8 videos, 8:00 PM, Analytics, Back, Create, Delete, Descrip`
  - log: `08:00:16 WARNING youtube: posted, link not readable: step 'read link' (post_press) failed: ScreenTimeout: waited 20s for 'share sheet'; on screen: 233, 4 subscribers, 8 videos, 8:00 PM, Analytics, Back, Create, Delete, Description`
  - log: `08:04:10 WARNING youtube: link retry after engage failed: step 'read link retry' (post_press) failed: RuntimeError: the You page has no 'View channel' / 'Your videos' entry`

### `ig_caption_field` (6)

- Root cause: The share screen was not up when the caption was typed.
- Fix / guard: Step proof.

- journal #128 instagram failed_before_post 2026-12-03T03:40:28: `the caption field is not on the share screen`
  - log: `03:40:28 WARNING instagram: failed before Share: the caption field is not on the share screen`
- journal #174 instagram failed_before_post 2026-12-05T09:59:18: `step 'caption' (pre_post) failed: RuntimeError: the caption field is not on the share screen`
  - log: `09:59:18 WARNING instagram: failed before Share: step 'caption' (pre_post) failed: RuntimeError: the caption field is not on the share screen`

### `g2g_check` (4)

- Root cause: The G2G brand check refused the sitting.
- Fix / guard: Guard (by design).

- journal #151 youtube failed_before_post 2026-12-04T16:39:02: `g2g check failed`
- journal #152 tiktok failed_before_post 2026-12-04T16:39:02: `g2g check failed`

### `ig_share_unconfirmed` (3)

- Root cause: Share pressed; the upload never left the phone (VPN died / editor draft dialog) or the tap was not confirmed.
- Fix / guard: The wait never presses Back on the editor; `Keep editing` on the discard dialog.

- journal #29 instagram unsure_after_post 2026-11-21T07:28:01: `share pressed, not confirmed: the share did not finish`
  - log: `07:24:51 WARNING instagram: non-ASCII characters dropped from the caption (the field mangles them)`
- journal #296 instagram unsure_after_post 2026-12-13T08:58:07: `share pressed, not confirmed: step 'wait for shared' (post_press) failed: RuntimeError: the share did not finish`

### `tt_gallery_length` (3)

- Root cause: The gallery tile length did not match the clip.
- Fix / guard: Length assert before Next.

- journal #153 tiktok failed_before_post 2026-12-04T18:18:23: `the gallery shows a 42s video, the clip is 51s`
  - log: `18:17:38 WARNING tiktok: the share sheet did not appear; trying the camera's gallery`
  - log: `18:18:23 WARNING tiktok: failed before Post: the gallery shows a 42s video, the clip is 51s`
- journal #225 tiktok failed_before_post 2026-12-07T14:11:05: `the gallery shows [64, 64, 42, 64, 52, 64]s videos, the clip is 12s`
  - log: `14:07:21 WARNING TikTok job in user 12 is running over on-device VpnService (mode='tun', tuns=['tun0']): TikTok VPNInterceptor flags Use-Vpn: 1! Move TikTok brands to mode='router_ssid' on an OpenWrt PassWall2 SSID.`
  - log: `14:11:05 WARNING tiktok: failed before Post: the gallery shows [64, 64, 42, 64, 52, 64]s videos, the clip is 12s`

### `yt_upload_unconfirmed` (2)

- Root cause: Upload pressed; the upload wait hit its cap or the tap was not confirmed.
- Fix / guard: Upload watch.

- journal #123 youtube unsure_after_post 2026-12-02T08:12:52: `could not confirm the Upload tap: the 'Upload Short' button is not on screen`
  - log: `08:12:31 WARNING youtube: no title field found; YouTube's default title is used; on screen: 80.8, 8:12 AM, Add details, Back, Home, K/S, Navigate up, Overview, Ringer silent., TikTok notification: Upload complete, VPN on., Wifi si`
- journal #240 youtube unsure_after_post 2026-12-10T07:52:26: `upload pressed, not confirmed: step 'wait for upload' (post_press) failed: RuntimeError: the upload wait hit its hard cap after 1201s`
  - log: `07:52:25 WARNING youtube: upload wait hit hard cap after 1201s; stopping`

### `ig_pre_post_other` (2)

- Root cause: A pre-post step did not reach its screen.
- Fix / guard: StepRunner.

- journal #228 instagram failed_before_post 2026-12-07T15:51:00: `step 'editor' (pre_post) failed: never reached 'instagram caption'`
  - log: `15:51:00 WARNING instagram: failed before Share: step 'editor' (pre_post) failed: never reached 'instagram caption'`
- journal #229 instagram failed_before_post 2026-12-07T16:10:48: `step 'editor' (pre_post) failed: never reached 'instagram caption'`
  - log: `16:10:48 WARNING instagram: failed before Share: step 'editor' (pre_post) failed: never reached 'instagram caption'`

### `transport_offline` (1)

- Root cause: adb dropped.
- Fix / guard: Relink rounds.

- journal #107 youtube failed_before_post 2026-12-01T10:23:43: `device offline`
  - log: `10:23:43 WARNING youtube: failed before Upload: device offline`

