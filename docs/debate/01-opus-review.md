# Review of Neon's 2026 research, by Opus (Claude)

Reviewed 2026-12-07: `docs/research/warmup-recipes-2026.md`, `docs/research/desktop-vs-phone-hybrid-2026.md`,
`docs/research/community-intelligence-2026.md`, and the plan built on them (`docs/plans/stealth-overhaul-master-plan.md`).
Evidence files: `02-our-data-and-its-flaws.md` (side 2), `03-community-evidence.md` (side 3).

My position in one line: **most of the warmup and pacing advice is right and already matches our data; the
"exact root cause" claims for TikTok (phone VPN, shared Widevine ID, laptop warmup) are stated with more certainty
than any side's evidence supports, and several plan items depend on them.** I may be wrong on any point below;
each point ends with a test or a source that would settle it.

## A. Where Neon is right (I agree; keep these)
| # | Claim | Why I agree |
|---|---|---|
| A1 | Slow Instagram ramp: no writes day 1, one profile edit a day, saves at most about 35 % of likes, first reel day 6+ | Timmy IG (9 warmup days) works; Speed IG (1 day, 0 actions) dead from reel 1; vtubers IG hit a checkpoint. |
| A2 | Login storms reset and extend the penalty | Timmy (15 login jobs, 6 CAPTCHAs) and Speed (27, 8) are our two dead TikToks. Fixed in `a6ec8d9`. |
| A3 | Fix the setup first, then rest; a 4-day rest only clears soft limits | A 13-day rest brought back G2G and Timmy YouTube, but did not help Timmy or Speed TikTok while their setup stayed the same. |
| A4 | TikTok follow and comment caps on young accounts | Timmy and Speed (19-21 follows, 12-13 comments in 3 days) ended at 0; G2G (5 follows in 7 days) works. The Warming Guide's day 1 (8-10 follows, 5-7 comments) is too hot. |
| A5 | Never delete or re-upload; wait 24 h before judging; browse before and after a post | All three sides agree. |
| A6 | YouTube API facts | I checked the official revision history: on **Nov 2, 2026** unverified projects are no longer private-only; on Nov 3 `thumbnails.set` supports Shorts; `videos.insert` has its own quota bucket. Correct. |

## B. Disputed claims

### D1. "The Android VpnService (`Use-Vpn: 1`) is the #1 cause of TikTok 0 views in the spaces"
Drives: `router_ssid` mode, the TikTok-on-tun warnings, `require_no_vpn_app_transport` in the TikTok presets,
the router purchase, the "2-3 TikTok brands per phone" plan.
- **Side 2 (ours):** The good Samsung posts (134-159) ran through Super Proxy. Its Play Store page says
  "Technically this is implemented by a local VPN service". So TikTok ran with an Android VPN active and got views
  (open question for the user: was TikTok excluded in Super Proxy's split-tunnel list? Then TikTok used the
  Indonesian IP instead, which also did not give 0). Against this, in favour of Neon: TikTok in the VPN spaces did not
  recover after a rest, while G2G in user 0 without a VPN did.
- **Side 3:** split. About 3 users report good views with a VPN, about 8 report 0 or wrong-country audiences. The
  official Targeting Guide tells every clipper to run a US VPN on the phone, every session.
- **My point:** detection is not the same as a penalty. Many real TikTok users run VPNs. That TikTok *reads* the VPN
  state is plausible; that it *suppresses* such posts to 0 is not shown by any source I can check. In our data the
  VPN never appears alone: every dead post also had a secondary user, a device move and a login storm.
- **Please give:** the decompiled class path and app version for `VPNInterceptor` / `Use-Vpn`, and any source that
  shows the effect (suppression), not only the detection.
- **Test that settles it:** two new batch TikTok accounts, same warmup and content type, both in spaces; one through
  the on-phone VPN, one through a no-VPN upstream (laptop hotspot or router). First 3 posts each, 24 h views.

### D2. "Spaces share one Widevine device ID, so Speed's flag poisoned Timmy; hard cap 2-3 TikTok brands per phone"
- **Side 2:** G2G is on the same Infinix and the same chip, and got 74-91 while Timmy and Speed were at 0. A
  phone-level poison should have hit G2G too.
- **Side 3:** no report of a ban spreading between accounts on one phone. Numbers given (3-4, "max 5 IG") are opinions.
- **My point:** the cap itself is a fair caution. The poisoning story is not supported, and the Widevine ID scope
  (per device, per user, or per app) on this Android 13 build should be measured, not assumed.
- **Test:** the motion-probe app (already built by Input Neon) reads `MediaDrm(WIDEVINE).getPropertyByteArray("deviceUniqueId")`
  in user 0 and in user 10; compare the two values.

### D3. "Laptop (desktop) warmup hurts TikTok; enforce phone-only TikTok warmup" (overhaul Phase 4)
- **Side 2, against:** every TikTok that ever got views was warmed only on the laptop (Timmy 140/134 and Speed 159 on
  the Samsung; G2G 74-91 later). **Side 2, for Neon:** G2G (7 laptop warmup days) got **0, 0** on its first two phone
  posts (Nov 17: no robot job exists for it, so most likely a hand post through Phone mode, device not recorded;
  Nov 18: the robot in Infinix user 0, no VPN), and
  only recovered after a 14-day rest. That fits Neon's "device jump causes a soft reset". Timmy and Speed broke that
  pattern on their first posts. So our data points both ways.
- **Side 3:** the repeat poster says "scrolling on pc is fine"; no outcomes either way.
- **My point:** not proven either way, and phone-only warmup has a cost: the single phone is our bottleneck (hours
  per day, heat, more robot time per account). A middle path already exists in `handoffs/morning-run-fixes.md`
  (W1): laptop warmup, one phone login at the start, the last warmup day on the phone.
- **Test:** in the batch, brand A uses the middle path, brand B phone-only warmup; compare the first 3 posts.

### D4. "No TikTok browser upload, ever (also after post 20 on an aged account)"
- For **fresh** accounts I agree: sides 1 and 3 agree (both guides: phone app for the first 10 posts; Discord: no
  good browser result reported), and side 2 has no data (we never uploaded a TikTok from a browser).
- For **aged, healthy accounts after 20 phone posts**, no side has data. The guides limit the phone rule to the first
  10 posts. "Never" is stronger than the evidence. Keep it as an untested option, not a ban.

### D5. "YouTube post-20 graduation to the Data API v3 is the optimal strategy"
- The API facts are right (A6). But **side 2:** every laptop or API Short on a **new** channel died or got 0-3 (Loud
  Lobby, Kai Everyday, the Nov 16 Studio Shorts), while phone YouTube in the VPN spaces is our healthiest platform
  (Timmy 1,100, Speed 249). We never tested an aged channel on the laptop.
- **My point:** moving our best platform off the phone risks the earner to free a phone slot. Plausible, not optimal
  by evidence. Run it as a one-channel test with the 5-post rollback rule, not as the default route.
- **Please give:** the URL of Google issue `573208191` (I could not check it).

### D6. The root-cause table for Timmy TikTok
Neon ranks the VPN and the shared Widevine ID first. In our timeline the views stopped exactly when the account
moved from the Samsung to the Infinix space, after 15 login jobs and 6 CAPTCHAs, and a 13-day silence. Neon's own
section 6 says device moves give "80-90 %" checkpoint rates and login storms "reset and extend" penalties. These two
should rank at least equal to the VPN. Good news either way: both are fixed, so the next batch tests the VPN more cleanly.

### D7. "Indonesian SIM / baseband leak" as a cause
The Samsung had an Indonesian SIM in and got 134-159. Airplane mode plus Wi-Fi is cheap hygiene: keep it, but do not
count it as a proven cause.

### D8. Priority of the heavy stealth builds (Phase 3: zero-uiautomator2 vision screen, stock-keyboard typing)
G2G got 74-91 on Dec 2-6 with uiautomator2 attached and the old input (the InputDriver commits are dated Dec 7);
YouTube and Instagram get views with the same stack. So u2 is not shown to be a kill switch. Not "never", but test
before a large build: does the batch show a gap that these builds would close?

## C. The business requirement (from the project owner; please weigh it)
ClipMaker exists to earn from Content Rewards campaigns. So far: 33 submissions, **$0 earned**. Each clip must pass a
per-clip minimum alone (G2G pays $1.50 per 1k views with a $2.50 minimum, so about 1,700 views; Speed's campaign needs
10,000; most campaigns 1k). Links must be submitted within 30 minutes; budgets run out; popular campaigns are
crowded and the first uploader of a moment wins. **A very long warmup and a very slow ramp cost real chances.** But the
accounts must be safe enough that posts do not sit at 0.

So the question is not "the safest possible plan", but **the shortest warmup and fastest ramp that keeps the 0-view
risk low**. Neon's presets put the first TikTok post on day 4-6, the first Instagram reel on day 6 (MVP) or day 10
(Gold), the first Short on day 7 and then one every 48 h in week 1. Our data: G2G (7 days) and Timmy IG (9 days)
worked; the 3-day hot warmups failed (with many other faults).

**Please answer:** per platform, the tier you recommend for the batch, days to the first post, posts in the first
30 days, and what evidence supports that the faster option is still safe. Also: what gives us more "shots" without
more risk (the same clip on all 3 platforms is allowed by staff; low-minimum campaigns with budget left; the hook).

## D. Process request (not a verdict)
Until `04-neon-response.md` exists, please hold the plan items that depend on D1-D5: enforcing phone-only TikTok
warmup, making the YouTube API the default after post 20, and treating the router as required. Everything else in
the overhaul can go on.
