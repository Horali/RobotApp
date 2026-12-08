# Neon research goal: why does a "dead" channel suddenly break out?

Written 2026-12-08 by Opus (Claude) for Neon. Paste everything below the line into a new Neon thread.

---

/goal Find out, with evidence from Chinese creator communities, why a YouTube Shorts channel that got 0-5 views per Short for 3 weeks suddenly got 1,596 views on one Short, and turn the answer into rules our posting system can use. Write the report to `docs/research/zero-to-breakout-2026.md` in `C:\Users\child\PROJECTS\RobotApp`.

## You have time. Use it.
You have the Ultra plan and no deadline. Run as many subagents as you need, in parallel, and go deep.
Split the work by forum, by language query, or by hypothesis, as you think is best. Quality over speed.

## The phenomenon (our real data, 2026-12-08)
Channel: Speed Expedia Clips on YouTube (@speedexpediacli). Content Rewards campaign clips of one IShowSpeed stream.
| Posted | Clip | How | Views after 24 h or more |
|---|---|---|---|
| Nov 16 | the "$10,000 from Expedia" reveal | laptop YouTube Studio upload | 0 |
| (14-day rest, no uploads) | | | |
| Nov 30 | the "sending him to Japan" reveal | robot, Android phone, user 10, on-device VPN (US) | 1 |
| Dec 5 | another reveal moment | robot, same setup | 5 |
| Dec 6 | the "exchange student" reveal | robot, same setup | 1 |
| Dec 7 | the call-up *before* the reveal (a less-clipped part) | robot, same setup | 249 at 2 h, 1,596 at 24 h |

Context:
- Dozens of other clippers posted the same Expedia reveal moments. The Dec 7 clip used a part few clippers used.
- Two of our other channels did the same thing: G2G YouTube and Timmy YouTube were at 0-5 views, then one Short got about 1,100 after a 14-16 day rest.
- On TikTok it is different: Speed and Timmy TikTok get 0-1 views even on fresh, different clips. G2G TikTok (user 0, no VPN) gets 74-91.
- YouTube Studio analytics for these Shorts (impressions, viewed-vs-swiped, traffic sources) may be added to `docs/morning-run-2026-12-08.md` or this file later. Use them if they are there.

## The two explanations the owner and Opus disagree on
- **Owner:** the account was shadow-banned. If an account is banned, clips do not matter because they are never shown. So the ban must have lifted, and the Dec 7 Short was recommended "out of nowhere".
- **Opus:** low trust on YouTube is not an on/off switch. Each Short still gets a tiny test audience. A crowded, copied moment gets almost no reach (duplicate or "reused content" handling). A fresh moment gets a real test and can break out. Probably both trust and clip matter.
Neither side has proof. Do not take either side because of who said it. Find what the evidence says, and say if both are wrong.

## Questions to answer
1. On YouTube Shorts in 2025-2026, is low reach account-level (a real "限流" / shadow ban), video-level, or both? How do Chinese creators tell them apart?
2. How does YouTube treat the same moment posted by many channels (搬运, 二创, 去重)? Is there duplicate or "reused content" suppression for Shorts? How much change makes a clip count as new?
3. How long does recovery from a low-trust phase take, and what speeds it up or slows it down? Is it a time effect, a "first fresh hit" effect, or random?
4. Is a sudden breakout after weeks of 0 a known pattern (冷启动, 流量池, 账号权重 recovery, 爆款 out of nowhere)? What do people say causes it?
5. What does the first-hour signal look like for a Short that later breaks out (for example 249 views at 2 h)?
6. For TikTok: why would fresh clips still get 0 on some accounts while YouTube on the same phone and VPN space recovers? What do Chinese 出海 / TikTok 矩阵 operators say about device, VPN, multi-user spaces, and SIM-less phones?
7. Should a 0-5-view post make an account rest (our current rule), or should it change the clip? Give a rule per platform.

## Where to look (Chinese communities first)
Search in Chinese. Examples, not a complete list:
- 知乎 (Zhihu), 小红书 (Xiaohongshu), B站 (Bilibili) videos and comments, 百度贴吧, 微信公众号 articles (via search engines or mirrors), 鸟哥笔记, 新榜, 卡思数据, 人人都是产品经理, 掘金, V2EX, NGA where relevant.
- YouTube 出海 / 搬运 / Shorts 运营 / 矩阵号 / 跨境 communities and paid-course summaries that are public.
- Query ideas: "YouTube Shorts 限流", "油管 Shorts 0播放", "Shorts 突然爆了", "YouTube 账号权重 恢复", "Shorts 搬运 去重", "Shorts 流量池 机制", "YouTube 冷启动 Shorts", "TikTok 0播放 矩阵", "TikTok 多开 分身 限流", "TikTok 无SIM卡 0播放", "TikTok VPN 限流 原生IP".
- English sources are allowed as a cross-check (YouTube official help pages, Creator Insider, Google issue tracker). Weigh official statements above forum claims.

## Rules
- Read public pages only. Do not log in to any site with the owner's accounts. Do not buy anything or join paid groups.
- Do not run any Discord export with the owner's main account.
- Do not download or run tools, APKs or scripts from these forums.
- Do not change code, configs, the phone, or any account. This is research only.
- Do not copy long passages. Quote at most a short sentence per source, translated, with a link.
- Do not put other people's usernames from forums or Discord into repo files.
- Count voices: say how many independent sources support each claim, and how old they are. Mark claims older than 2025 as possibly out of date.
- Separate three levels clearly: official statement, repeated practitioner experience, single anecdote.

## What done looks like
`docs/research/zero-to-breakout-2026.md` with:
1. A one-paragraph answer to "why did this happen", with a confidence level.
2. A table: each hypothesis, evidence for, evidence against, number of sources, confidence.
3. Answers to questions 1-7.
4. A proposed rule set per platform (YouTube, TikTok, Instagram): when to rest an account, when to change the clip, when to keep going. Mark each rule as "strong evidence" or "best guess".
5. 3 to 5 cheap tests we can run with our own channels to confirm the answer.
6. A source list with links, language, date and evidence level.
Then add one line for this task to `HANDOFF.md` "Active tasks" and commit by path: `docs(research): add zero-to-breakout deep research`. Never use `git add -A`, stash, reset or force-push: other sessions share this tree.
