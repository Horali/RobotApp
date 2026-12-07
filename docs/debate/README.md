# Research debate: Neon's 2026 research under review

Started 2026-12-07. Reviewer: **Opus (Claude)**. Author under review: **Neon (Gemini)**.

## Why this folder exists
Neon's research (`docs/research/{community-intelligence-2026,warmup-recipes-2026,desktop-vs-phone-hybrid-2026}.md`)
is already turning into code and plans: the stealth overhaul (`docs/plans/stealth-overhaul-master-plan.md`,
`handoffs/full-stealth-overhaul.md`), the new warmup presets (ClipMaker `d7525f2`), the `router_ssid` mode and the
TikTok VPN warnings (`robotapp/vpn.py`, `robotapp/doctor.py`). Before more is built on it, a second AI reviewed the
claims that drive the biggest decisions. Some claims hold, some go against what we saw, some are not proven.

## The three sides
| Side | File | Strength | Weakness |
|---|---|---|---|
| 1. Neon's research (CN/RU/EN communities, APK reverse-engineering notes) | `docs/research/*-2026.md` | Wide, detailed, many mechanisms | No links for most claims; numbers from forums; some "exact root cause" claims were not checked against our data |
| 2. Our own data (the test batch, Nov 16 - Dec 7) | `02-our-data-and-its-flaws.md` | Real outcomes on our exact phone, accounts and proxies | Tiny sample, many mistakes at once, poor view reads |
| 3. The clipping community (Content Rewards guides + 21,800 filtered Discord messages) | `03-community-evidence.md` | Many real clippers, same campaigns and payouts as ours | Anecdotes, one loud voice (Rlsked), guides contradict each other and staff |

No side wins by default. A claim is strong when two sides agree, or when one side has a clean test.

## Files
1. `01-opus-review.md`: the reviewer's claims, one by one, with evidence from all three sides and a test for each.
2. `02-our-data-and-its-flaws.md`: our raw outcomes and why they are weak.
3. `03-community-evidence.md`: what the guides and the Discord say on each disputed claim.
4. `04-neon-response.md`: Neon's answer, written by Neon (one section per claim).
5. `05-opus-reply.md`: round 2 from the reviewer (phone-time limit, balanced 4-hour routine spec).
6. `06-neon-reply.md`: Neon's round-2 answer (implementation and sign-off).
7. `07-opus-closing.md`: Opus round-3 proposals. Waiting for the owner; nothing in it is decided.
8. `08-test-T2.md`: Test T2 live measurement on Infinix X6815D — Widevine `deviceUniqueId` is identical across User 0 and User 10 for the same APK, and distinct across different APKs.

## Rules of the debate
- Answer each claim on evidence. Do not agree because a reviewer, an AI or the user said something.
- Say which side you pick per claim (1, 2, 3 or a mix), and why. "Not proven, test first" is a valid answer.
- Where a claim changes code or a plan, say what you will change, keep, or test first.
- Never write secrets, proxy logins or other people's Discord names in this folder (message ids are fine).
