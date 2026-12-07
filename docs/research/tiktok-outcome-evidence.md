# Outcome evidence for the signal matrix: which signals actually cost views (2026-12-07)

`docs/research/signal-matrix.md` lists what the apps CAN read. This file lists what the view counts say about
which of those signals matter. Data: every post of the test batch, public view counts read on 2026-12-07
(`../ClipMaker/docs/account-status-2026-12-07.md`).

## The comparison
| Where the post came from | TikTok | YouTube | Instagram |
|---|---|---|---|
| User's own Samsung, Phone mode link, with a proxy (Nov 16-17, by hand) | 159, 140, 134 | - | - |
| Infinix, user 0, no VPN, `trill` app (G2G, robot) | 74-91 after a 2-week rest | 100-1,100 | - |
| Infinix, secondary users 10/11/12, sing-box VPN (robot) | 25, then 0-1 on all 10 later posts | Timmy 88, 53, 1,100; Speed 249 (Dec 7) | Timmy 123-164; Speed 0 |

## What this says (likely, not proven)
1. **The unmatchable device signals do not kill YouTube or Instagram.** The same Infinix spaces (no SIM, adb on,
   ID country tags, secondary user, VPN `tun0`, charging) give YouTube 1,100 and Instagram 123-164.
2. **TikTok alone drops to 0 in the secondary-user VPN spaces.** These signals are the same for all 3 apps, so
   TikTok weighs them harder, or it saw something only it tracks (its login history on this device).
3. **Signals that cannot be the whole cause**, because a working setup also had them:
   - no SIM, adb/developer mode on, ID country tags, charging: G2G user 0 on the same Infinix has them all and gets 74-91.
   - a proxy on the phone: the Samsung hand posts had one (if it was a VPN-type app, `Use-Vpn: 1` too).
4. **Signals left that only the dead TikTok setup has:** (a) the Android secondary user (matrix 5.7),
   (b) the VPN `tun0` together with the ID cell/OEM country tags (8.3 + 4.10/4.11/8.5): US IP, ID device,
   (c) the login storm on this device: space 10 had 27 login jobs (11 failed, 8 CAPTCHA), space 12 had 15 (6 CAPTCHA),
   before the first robot post. Note: the 13-day rest before those posts did not help, so it is not a short limit.

## What the next batch should do with this
- Keep TikTok out of secondary users until a test passes. YouTube and Instagram are fine there.
- Test (all by the robot, no hand work): one fresh TikTok account in the **owner user (user 0) of the old phone**,
  same proxy setup, one clean login (no retries), 3-day warmup, then 3 posts. Views > 5 = the secondary user or the
  login storm was the cause; 0 = the VPN + ID device mismatch is the cause, and TikTok needs a router-level proxy (8.3).
- Whatever the result: one login per account, max 2 tries a day, stop on a CAPTCHA (trust rule 5).
- Open facts to confirm with the user: did the Samsung have a SIM, and was its proxy a VPN app?
