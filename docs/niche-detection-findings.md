# Niche Detection Findings (VTubers Brand)

## 1. Scope and Corpus Audited
We audited four saved capture roots on 2026-12-15 to find why `creators.is_niche` missed real VTuber clips:
- `RobotApp-nsf2/data/nichebench` (27 directories, 2026-12-15 afternoon/evening probes)
- `RobotApp/data/nichebench` (2 directories)
- `RobotApp-niche/data/nichebench` (17 directories, 2026-12-15 early probes)
- `RobotApp/data/s11-2026-12-14` (27 directories, S11 captures)

Across these four roots, deduplicating per directory on player frames (excluding ads and own account `vtubersclips70`) gave:
- **Instagram:** 156 organic feed Reels (baseline hits: `3/156`) and 39 seed/stream Reels (baseline hits: `11/39`).
- **TikTok:** 108 organic For You videos (baseline hits: `3/108`) and 88 seed/stream videos (baseline hits: `35/88`).
- **YouTube:** 47 organic Shorts feed items (baseline hits: `0/47`) and 20 seed/stream items (baseline hits: `6/20`).

---

## 2. Per-App Screen Text Inventory

### Instagram Reels
- **Available on screen:**
  - `:id/clips_author_username`: primary handle and collaborators (`"braceyourselfgames and hololiveproduction_en"`).
  - `:id/clips_media_component`: `"Reel by <handle>. Double tap to play or pause."`
  - `:id/inline_follow_button` (`desc`): `"Follow <display name>"` (e.g. `"Follow Random Vtuber Clip"`, `"Follow 鈴鳴つづり.... Fan account"`).
  - Unlabeled audio row below `:id/clips_author_username`: `"<artist> · <track>"` (or `"Template from <user>"`).
  - `:id/clips_caption_text` / caption container: caption and hashtags (often truncated with `…`).
- **Currently read by robot:** `reel_metadata()` returns only `authors[0]` and caption. It drops collaborator handles (`authors[1:]`), display name, and audio text.

### TikTok
- **Available on screen:**
  - `:id/title`: creator display name (often Japanese or English, e.g. `"星街すいせい(本物)"`, `"白上フブキ@ホロライブ"`).
  - `:id/user_avatar` (`desc`): `"<display name> profile"`.
  - `:id/desc`: caption and hashtags (often truncated with `…more` or `"See original"`).
  - `:id/psc` (`desc`): sound label (`"Sound: original sound - <handle> by <artist>"` or `"Sound: <track> by <artist>"`).
  - `:id/ptm`: music label (`"Contains: <track> - <artist>"` or `"<track> - <artist>"`).
  - `:id/vp6`: related search bar (`"Search · <topic>"`, e.g. `"Search · nerissa and calli"`, `"Search · hololive justice"`).
  - `:id/be2`: anchor tag (e.g. `"Anime · The Apothecary Diaries"`, `"Explore NFL 2026"`).
  - `:id/tv_upvote`: repost badge (`"<creator> reposted"`).
- **Currently read by robot:** `_extract_meta()` reads only `:id/title` and `:id/desc`. It ignores `:id/psc`, `:id/ptm`, `:id/vp6`, and `:id/be2`.
- **Trap to exclude:** Never read `:id/tv_upvote` for niche detection. In `r1_tt` and `r2_tt`, `"Doron’s World reposted"` appeared on Roblox, Jujutsu Kaisen, and Zelda clips that are off-niche.

### YouTube Shorts
- **Available on screen:**
  - Channel `@handle` and `"Go to channel <name>"` / `"Subscribe to <name>"` (via a11y nodes or `vision:ocr` in Litho frames).
  - Video title / caption lines in lower-left (`y = 0.78..0.88` of height).
  - Lower linked-video or sound line (`y = 0.84..0.90` of height, e.g. `"Ina Is Back! And Nerissa And Kiara."`).
  - Related search pill (`y = 0.70..0.77` of height, `"Search \"ina funny moments\""`).
- **Currently read by robot & bugs found:**
  1. `_extract_shorts_meta()` cuts off the lower linked-video/audio line with `wrap_gap` (so `"Ina Is Back! And Nerissa And Kiara."` in `nsf2_yt_pre6/screen-0018-ocr.json` is dropped).
  2. `_extract_shorts_meta()` scans `@handle` across `0.08 * height .. 0.90 * height`. In `pm_yt_seed_1803/screen-0148-ocr.json`, an in-video watermark `"subscribe to @itsredeofficial :)"` at `y=355` replaced the real channel `@kyrosmellz` at `y=1892`.
  3. `_shorts_loop()` in `youtube.py` calls `_extract_shorts_meta()` without OCR fallback on blank Litho Shorts containers.

---

## 3. Audit of `20261215-190111-554524-instagram-pm_ig_seed_1901` (Feed Reels)

The robot seeded `@robocosan_hololive` (10 verified watches) and then sampled 8 unique Reels in the Reels tab (`screen-0092` through `screen-0102`), scoring `0/8` niche:

| Screen | Screen texts (handle, display name, audio, caption) | Robot verdict | Human verdict | Why missed / notes |
| :--- | :--- | :--- | :--- | :--- |
| `screen-0092` | `mariahgreen_` / `Mariah McKinley Green` / `José Maeh · Todo estará bien` / `The sweetest and best year yet!!!! They just …` | Off-niche | Off-niche | Correct reject |
| `screen-0093` | `kimberllimac` / `Kimberlli Mac` / `Lana Del Rey · Cinnamon Girl` / `long luscious hair in every lifetime …` | Off-niche | Off-niche | Correct reject |
| `screen-0094` | `lifewith.lindss` / `Lindsey Storm` / `Twenty One Pilots · Oh Ms Believer` / `Your reminder of what Christmas is all abou …` | Off-niche | Off-niche | Correct reject |
| `screen-0095` | `darlynvanesaa` collab `darlyn.vanessaa` / `Darlyn Vanesa` / `Mariah Carey · Obsessed` / `I can and will. …` | Off-niche | Off-niche | Correct reject |
| `screen-0096..0097` | **`randomvtubersclip`** / **`Random Vtuber Clip`** / `''` / **`Miko Only Wanted to Sing! …`** | **Off-niche** | **NICHE** | `vtubers` is glued inside `randomvtubersclip` so word-boundary regex fails; `fan_pages` is empty for `vtubers`; `inline_follow_button` display name is not read; `Miko` alone is ambiguous |
| `screen-0098` | `the.christmas.nook` / `The Christmas Nook ..✨..` / `Wham! · Last Christmas` / `10 days until Christmas! ..✨.. #christm …` | Off-niche | Off-niche | Correct reject |
| `screen-0099..0101` | `wanisa_photography` / `Wanisa Photography` / `Piero Piccioni · Arizona Dreaming (Remastered)` / `Turning my expensive hobby into images …` | Off-niche | Off-niche | Correct reject |
| `screen-0102` | `yourcozycottage` / `lyndsey estes \| home, recipes & family` / `Lindsey Stirling · Carol Of The Bells` / `Not a minimalist Christmas. Give me the …` | Off-niche | Off-niche | Correct reject |

---

## 4. Missed VTuber Clips and Intentional Non-Matches Across Saved Runs

### Missed Organic Feed Items (IG and YT)
| App / Run / Screen | Screen texts | Robot | Human | Why missed |
| :--- | :--- | :--- | :--- | :--- |
| IG `pm_ig_seed_1749/screen-0049` | `hololiveid_official` / `hololive (Bahasa Indonesia)` / `[Anime] Galaksi Robo Sakti …` | Off | **NICHE** | `hololive` glued in `hololiveid` (`_` turns to space, leaving `hololiveid`) |
| IG `pm_ig_stream_1835/screen-0082` | `momenzuvt` / `Momenzu (モメンズ)` / `She asked for the map. The chest handed h …` | Off | **NICHE** | Known VTuber clipper not in `fan_pages` or keywords |
| IG `pm_ig_seed_1901/screen-0096` | `randomvtubersclip` / `Random Vtuber Clip` / `Miko Only Wanted to Sing! …` | Off | **NICHE** | Glued `vtubers` in handle + unread display name `"Random Vtuber Clip"` |
| IG `r1_ig_b/screen-0063` | `momenzuvt` / `Momenzu (モメンズ)` / `Where did Kyoko's money go? Internal serve …` | Off | **NICHE** | Known VTuber clipper not in `fan_pages` or keywords |
| IG `r5_ig/screen-0041` | `wang_peanuts` / `wang` / `Anime Ringtones...` / `Can i get trial zeta for 2 days kobo;v …` | Off | **NICHE** | Co-mention of two hololive ID members (`zeta` + `kobo`) without `hololive` |
| IG `r5_ig/screen-0045` | `randomvtubersclip` / `Random Vtuber Clip` / `Let's Count from 1 to 100 with Zeta! …` | Off | **NICHE** | Glued `vtubers` in handle + unread display name |
| IG `ig-feed-s11d/read-014` | `hololiveproduction_en` / `hololive (English)` / `Kronies, never give up... feat. #OuroKronii …` | Off | **NICHE** | Glued `hololiveproduction`, `ouro`+`kronii`, `kronies` missing |
| IG `ig-feed-s11d/read-022` | `suzunatsuzuri` / `鈴鳴つづり.... Fan account` / `the .. …` | Off | **NICHE** | Hololive member JP name in unread display name + glued handle `suzunatsuzuri` |
| YT `nsf2_yt_pre6/screen-0018-ocr` | `@SimpostingCh` / `This Superchat Is Slick It Caught Ina Off` / `Search "ina funny moments"` / `Ina Is Back! And Nerissa And Kiara.` | Off | **NICHE** | Lower line `"Ina Is Back! And Nerissa And Kiara."` and search pill dropped; member names missing |
| YT `pm_yt_seed_1803/screen-0146-ocr` | `@HoloShortClips` / `Biboo Shows Men's Worst Nightmare!!` | Off | **NICHE** | `holo` glued in `@HoloShortClips`; `biboo` missing |
| YT `r1_yt/screen-0046` | `@PebbleSonaa` / `I Challenged Biboo to Edit Her Own Clips...` | Off | **NICHE** | Known clipper handle `@PebbleSonaa` and `biboo` missing |
| YT `r2b_yt/screen-0038` | `@Vadur` / `Raora's Gaming Side Chick` | Off | **NICHE** | Hololive EN member `raora` missing |

### Key Missed Seed and Stream Items (IG, TT, YT)
- **IG (`25` missed across `pm_ig_seed_1730`, `pm_ig_stream_1757`, `pm_ig_stream_1835`, `r1_ig_b`, `r2_ig`, `r3_ig`, `r4_ig`):** `hololiveproduction_en` (glued), `braceyourselfgames and hololiveproduction_en` (collaborator dropped by `reel_metadata`), `kureijiollie` (glued handle + display name `Kureiji Ollie クレイジー・オリー` unread), `kobokanaeru` (`こぼ @ホロライブ` display name unread + audio `Mori Calliope`), `moonahoshinova` (glued handle + display name unread).
- **TT (`52` missed across `nsf2_tt_seed3`, `pm_tt_seed_1722/1738/1849`, `pm_tt_stream_1824/1912`, `r1_tt`, `r2_tt`):** `星街すいせい(本物)`, `猫又おかゆ(本物)` (`#猫又おかゆ`), `沙花叉クロヱ` (`Sakamata Chloe`, `Takane Lui`, `Murasaki Shion`), `AZKi`, `白上フブキ@ホロライブ` (truncated caption, JP handle `#鷹嶺ルイ`), `博衣こより..ホロライブ`, `ハンギョドン` (`戌神ころね` / `Korone Inugami`), `ぺぽる(Peporu)` (`Hakos Baelz`), `キツネ好き〜` (`#ホロライブ #輪堂千速`), `hololiveclips26` (glued + `nerissa` + `Search · nerissa and calli`), `via_clip>~<` (`Moco-chan` + `Fuwawa`), `Pebblesonaa` (`Biboo`).
- **YT (`14` missed across `pm_yt_seed_1803`, `pm_yt_seed_1840`):** `@hololiveEnglish` (`hololive` glued before `English` in camelCase handle) and `@KosekiBijou` (`kosekibijou` glued, `音乃瀬奏`, `biboo`).

### Intentional Non-Matches (False-Hit Traps Checked)
- IG `hellobeacon` (`SOMETIMES YOU HAVE TO MAKE SOME …` / `Beacon`): Critical Role beacon account that surfaced via an unrelated search. Must stay **off-niche**.
- TT `taotan cos (*´꒳`*)` (`YOLO IS MY NINJA WAY`): Naruto cosplayer from search stream. Must stay **off-niche**.
- IG `r5_ig/screen-0037` `2kd_zeta` / `ZetaNova` (`Thankyou ItashaDomei Day 1`): Car itasha account mentioning `zeta` alone (without `vestia` or `hololive`). Single-word `"zeta"` must stay excluded.
- TT `r1_tt` / `r2_tt` `Doron's World reposted` on Roblox (`UncleAndrewRants`), Jujutsu Kaisen (`manganimist`), and Zelda (`•°Bunnzy°•`): Repost badge `:id/tv_upvote` must be ignored.
- Ambiguous standalone words/names: bare `切り抜き` (used by non-VTuber clippers like `ひろゆき`), single words `miko`, `ina`, `kiara`, `luna`, `subaru`, `sora`, `marine`, `aqua`, `mio`, `okayu`, `korone`, `kobo`, `zeta`, `moco`, `gigi`, `irys`, `advent`, `justice`, `myth`, `promise`, `regloss`, `flow glow`, and `*vt` (Vermont handles). All stay **excluded** unless paired or qualified.

---

## 5. Ranked Fixes (Zero Runtime AI Cost)

1. **Rank 1 — Expand `vtubers` brand data, text normalization, compound handle rules, and co-occurrence groups (`plan.py`, `creators.py`, `seedbench.py`):**
   - Normalize `NFKC` and strip zero-width/bidi characters in `niche_match()`.
   - Add Japanese and English VTuber terms (`ホロライブ`, `にじさんじ`, `ホロライブ切り抜き`, etc.), all Hololive JP/ID/EN/DEV_IS full member names in EN and JP, verified fan clippers (`momenzuvt`, `pebblesonaa`, `simpostingch`, etc.), and unambiguous nicknames (`robocosan`, `pekora`, `biboo`, `kronii`, `baelz`, `fuwamoco`, `raora`, `chibidoki`, etc.).
   - Add `compound_roots` (for glued handles/hashtags like `randomvtubersclip`, `hololiveid`, `kosekibijou`, `hololiveEnglish`), `fan_handle_patterns` (`holo*` and `niji*` clip/fan/branch tokens), `platform_seeds` exact creator handle matching, and `cooccur_groups` (`>= 2` distinct member short names from the same branch, catching `Zeta + Kobo` and `Ina + Nerissa + Kiara`).
   - Keep `GAMING_WORDS` excluded for `vtubers`.
2. **Rank 2 — Multi-field per-app screen extraction (`niche_extract.py`) + YouTube Shorts fixes (`youtube.py`):**
   - Extract IG collaborators, `inline_follow_button` display names, and Reel audio (`Artist · Track`, excluding `Template from ...`).
   - Extract TT `:id/psc` sound handles/artists, `:id/ptm` music, `:id/vp6` search topic, and `:id/be2` anchors while excluding `:id/tv_upvote` reposts.
   - Extract YT Shorts lower linked-video/audio lines and `Search "..."` pills. Fix `_extract_shorts_meta` to prefer `@handle` in the bottom metadata band (`y >= 0.60 * height`) over in-video watermarks, and use OCR fallback in `_shorts_loop`.
   - Wire `extract_niche_signals` across `instagram.py`, `tiktok.py`, `youtube.py`, `search_stream.py`, `organic_feed.py`, `first_post.py`, `nichebench.py`, and `tools/nsf2_replay.py`.
3. **Rank 3 — Reviewable auto-learned creators (`learned_creators.py`):**
   - Store candidates in `data/learned_creators.json`. Promote a creator handle to `approved` only after `3+` distinct clips match via static rules (never self-reinforced from learned handles), recording `promoted_at`, `source`, `matched_count`, and sample captions, with a `rejected` override list.

---

## 6. Saved-Screen Replay Results (Step 5)

The script `tools/niche_detection_replay.py` replayed all four saved capture roots (`499` unique player screens across `73` directories). It compared the old `LEGACY_VTUBERS_TERMS` matcher against the new `creators.niche_reason` and `extract_niche_signals` matcher.

| App | Surface | Unique items | Before hits | After hits | Gain | Regressions |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| Instagram | Organic feed | 157 | 3 | 12 | +9 | 0 |
| Instagram | Seed / stream | 39 | 11 | 36 | +25 | 0 |
| TikTok | Organic feed | 119 | 3 | 3 | +0 | 0 |
| TikTok | Seed / stream | 118 | 51 | 117 | +66 | 0 |
| YouTube | Organic feed | 47 | 0 | 4 | +4 | 0 |
| YouTube | Seed / stream | 19 | 6 | 19 | +13 | 0 |
| **Total** | **All** | **499** | **74** | **191** | **+117** | **0** |

The new matcher raised hits from `74/499` (`14.8%`) to `191/499` (`38.3%`). Organic feed hits rose from `6/323` to `19/323` (`+13`), with `0` regressions on items that matched before. We inspected all `117` new matches and found `0` false hits. Offline `tools/nichebench.py --no-local` passed `legacy(modeled) 9/9` with `0` regressions.

### 20-Item Hand-Check Audit
We audited all `13` new organic feed matches, `6` new seed matches across all three apps, and `5` hard negative screens (`20` sampled items shown below; `0` false hits):

| # | App / Surface | Capture Screen | Creator / Display Name | Caption Snippet | Before | After Verdict | Match Reason / Note |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | YT / feed | `nsf2_yt_pre6/screen-0018-ocr.json` | `@SimpostingCh` | `This Superchat Is Slick It Caught Ina Off` | Off | **NICHE** | `fan:simpostingch` (+ `ina funny moments`) |
| 2 | IG / feed | `pm_ig_seed_1749/screen-0049.json` | `hololiveid_official` / `hololive (Bahasa Indonesia)` | `[Anime] Galaksi Robo Sakti …` | Off | **NICHE** | `seed_handle:hololiveid_official` |
| 3 | YT / feed | `pm_yt_seed_1803/screen-0146-ocr.json` | `@HoloShortClips` | `Biboo Shows Men's Worst Nightmare!!` | Off | **NICHE** | `fan_handle:holoshortclips` (+ `biboo`) |
| 4 | IG / feed | `pm_ig_stream_1835/screen-0082.json` | `momenzuvt` / `Momenzu (モメンズ)` | `She asked for the map. The chest handed h…` | Off | **NICHE** | `fan:momenzuvt` |
| 5 | IG / feed | `pm_ig_seed_1901/screen-0096.json` | `randomvtubersclip` / `Random Vtuber Clip` | `Miko Only Wanted to Sing! …` | Off | **NICHE** | `compound:vtuber` |
| 6 | IG / feed | `r1_ig_b/screen-0063.json` | `momenzuvt` / `Momenzu (モメンズ)` | `Where did Kyoko's money go? Internal…` | Off | **NICHE** | `fan:momenzuvt` |
| 7 | IG / feed | `r1_ig_b/screen-0077.json` | `hololiveproduction_en` / `hololive (English)` | `[New hologra‼] …` | Off | **NICHE** | `seed_handle:hololiveproduction_en` |
| 8 | YT / feed | `r1_yt/screen-0046.json` | `@PebbleSonaa` | `I Challenged Biboo to Edit Her Own Clips...` | Off | **NICHE** | `fan:pebblesonaa` |
| 9 | YT / feed | `r2b_yt/screen-0038.json` | `@Vadur` | `Raora's Gaming Side Chick` | Off | **NICHE** | `kw:raora` |
| 10 | IG / seed | `pm_ig_seed_1730/screen-0035.json` | `hololiveproduction_en` / `hololive (English)` | `⚾ #hololiveDodgers ⚾ …` | Off | **NICHE** | `seed_handle:hololiveproduction_en` |
| 11 | IG / seed | `pm_ig_seed_1730/screen-0048.json` | `hololiveproduction_en` / `hololive (English)` | `"I think I'm a bit tipsy... Can I…` | Off | **NICHE** | `seed_handle:hololiveproduction_en` |
| 12 | TT / seed | `nsf2_tt_seed3/screen-0041.json` | `猫又おかゆ(本物)` | `猫又おかゆ(本物) · 2025-05-26 Reporting…` | Off | **NICHE** | `kw:猫又おかゆ` |
| 13 | TT / seed | `nsf2_tt_seed3/screen-0042.json` | `猫又おかゆ(本物)` | `猫又おかゆ(本物) · 2025-05-25 I tried sing…` | Off | **NICHE** | `kw:猫又おかゆ` |
| 14 | YT / seed | `pm_yt_seed_1803/screen-0044-ocr.json` | `@hololiveEnglish` | `The Smartest Milkmaids 2.0` | Off | **NICHE** | `seed_handle:hololiveenglish` |
| 15 | YT / seed | `pm_yt_seed_1803/screen-0048-ocr.json` | `@hololiveEnglish` | `They won't leave me alone #prank` | Off | **NICHE** | `seed_handle:hololiveenglish` |
| 16 | IG / feed | `nsf2_ig_pre3/screen-0023.json` | `mini_highlandcow` / `Grand Cru Miniature...` | `We are so excited to announce that…` | Off | Off-niche | Correct reject (cattle farm) |
| 17 | IG / feed | `pm_ig_seed_1749/screen-0037.json` | `foreverafterinstantly` / `Luxury Wedding Cont...` | `From a white Christmas to the winter…` | Off | Off-niche | Correct reject (wedding) |
| 18 | IG / seed | `pm_ig_stream_1757/screen-0059.json` | `hellobeacon` | `SOMETIMES YOU HAVE TO MAKE SOME …` | Off | Off-niche | Correct reject (Critical Role trap) |
| 19 | IG / seed | `pm_ig_stream_1757/screen-0067.json` | `hellobeacon` | `NO, IT'S OKAY. She has a plan. ⚔️✨ …` | Off | Off-niche | Correct reject (Critical Role trap) |
| 20 | IG / feed | `pm_ig_stream_1757/screen-0106.json` | `chelseabythe.sea` / `C H E L S E A` | `Christmas by the sea, the Nantucket...` | Off | Off-niche | Correct reject (holiday travel) |

(Other new feed items beyond the 20-row sample—`r5_ig/screen-0041.json` `cooccur:kobo+zeta`, `r5_ig/screen-0045.json` `compound:vtuber`, `ig-feed-s11d/read-014.json` `seed_handle:hololiveproduction_en`, and `ig-feed-s11d/read-022.json` `compound:suzunatsuzuri`—plus hard negative screens `2kd_zeta`, `taotan cos`, and TT `:id/tv_upvote` reposts also scored with `0` false hits.)

---

## 7. Live Feed-Only Probe Verdicts (Step 6)

### Instagram (`20261215-221026-732213-instagram-nd_ig_4`)
We ran the live Instagram probe (`nd_ig_4`) on Infinix User 11 at `22:10` WIB with `--feed-only --sample-feed 10 --minutes 6`. The probe read `10` positions (`7` unique Reels) and extracted creator handles, display names, and audio lines without errors. All `7` sampled Reels came from non-niche lifestyle accounts, so the robot scored `0/7` niche with `0` false hits.

| # | Creator | Display Name (`inline_follow_button`) | Audio | Caption Snippet | Robot Verdict | Human Verdict | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | `allegrairl` | `Allegra Kay \| Motherhood + Lifestyle` | `Meta AI` | `some things change & some things stay th …` | Off-niche | Off-niche | Correct reject |
| 2 | `annaward__` | `Anna Ward` | `Olivia Rodrigo · honeybee` | `One month of married life .. #2026bride …` | Off-niche | Off-niche | Correct reject |
| 3 | `thebeautyloverl` | `Beauty & Skincare` | `Auni · Twinkling Lights (Reimagined)` | `Flower Knows Snow Ballet Luminous …` | Off-niche | Off-niche | Correct reject |
| 4 | `jasellenajar` | — | `Wham! · Last Christmas` | `A Christmas morning for the girls! ...... …` | Off-niche | Off-niche | Correct reject |
| 5 | `nikimariephoto` | `Niki Marie Taylor` | `Laufey · Winter Wonderland` | `I’m about to become insufferable and I’m s …` | Off-niche | Off-niche | Correct reject |
| 6 | `herdingthemoose` | `Bailey and Moose` | `Kelly Clarkson · Underneath the Tree` | `Seriously people! I can’t live without my mo …` | Off-niche | Off-niche | Correct reject |
| 7 | `kenzzlauren` | `kenzie lauren` | `Martin Winch · Wicked Game` | `GIVEAWAY: WIN A VERMONT GETAWAY! …` | Off-niche | Off-niche | Correct reject (Vermont trap) |

### TikTok (`20261215-221640-586676-tiktok-nd_tt_1`)
We ran the live TikTok probe (`nd_tt_1`) on Infinix User 11 at `22:16` WIB with `--feed-only --sample-feed 10 --minutes 6`. The probe read `10` positions (`7` unique For You items) and extracted `:id/psc`, `:id/ptm`, `:id/vp6`, and `:id/be2` fields. The robot scored `2/7` niche with `0` false hits and `0` misses. Item #5 (`hololiveDreams English Account` / `hololivedreams_en_`) had a cut caption and glued brand words, so the legacy matcher would have missed it.

| # | Creator (`title`) | Sound Handle (`psc`) | Music / Topic / Tag | Caption Snippet | Robot Verdict (Reason) | Human Verdict | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | `......................... ..` | — | `Ketawa Lebay by Ketawa Lebay` | `#miniso #store #unboxingvideo #haul #viralfyp` | Off-niche | Off-niche | Correct reject |
| 2 | `Marvel Entertainment` | `marvel` | `Movie · Avengers: Doomsday` | `Letitia Wright dazzles at the World Premiere…` | Off-niche | Off-niche | Correct reject |
| 3 | `mari ૮৹⋆ ˚｡⋆` | `eviiefaeriie` | `Lovesong - beabadoobee` / `doshua dances` | `the miniso at my mall is stupid… #chiikawa` | Off-niche | Off-niche | Correct reject |
| 4 | `宮森求` | `fuckokokok` | Topic: `miko stay home` | `#Hololive #SakuraMiko See original` | **NICHE** (`compound:hololive`) | **NICHE** | Glued `#SakuraMiko` + `#Hololive` |
| 5 | `hololiveDreams English Account` | `hololivedreams_en_` | `夢色ワンダー (Instrumental) - hololive IDOL PROJECT` | `A solo event focusing on individu…` | **NICHE** (`compound:hololive`) | **NICHE** | Legacy matcher missed (glued + cut caption) |
| 6 | `Saturn ཁ ˖Ი..⋆` | `sweetlyricsm` | `December - Ariana Grande` | `Photo holiday menu looking real good …` | Off-niche | Off-niche | Correct reject |
| 7 | `Sammy ☻` | — | `Avril Lavigne` | `time to go Jason & Lucia … #chrisandsammy` | Off-niche | Off-niche | Correct reject |

### YouTube (`20261215-222627-862175-youtube-nd_yt_1`)
We ran the live YouTube probe (`nd_yt_1`) on Infinix User 11 at `22:26` WIB with `--feed-only --sample-feed 10 --minutes 6`. VPN startup passed, but `robotapp/adb.py` stopped before UI sampling with `RuntimeError: com.google.android.youtube is not installed in user 11`. `dumpsys package` confirms YouTube is installed in User 11, and this cold-user launch error also occurred once on Instagram (`nd_ig_1`). We restored Infinix to User 0 (`Asia/Jakarta`, no active lock) after each probe. Offline replay (`tools/niche_detection_replay.py`) verified YouTube Shorts extraction and matching gains (`0/47` to `4/47` feed, `6/19` to `19/19` seed, `0` false hits).

### Live Probe Summary

| App | Probe Label | Outcome | Feed Score | False Hits | Notes |
| :--- | :--- | :--- | :--- | ---: | :--- |
| Instagram | `nd_ig_4` | `PASS` | `0/7` (`10` positions) | `0` | Extracted display names and audio live (`7` lifestyle items) |
| TikTok | `nd_tt_1` | `PASS` | `2/7` (`10` positions) | `0` | Caught `#SakuraMiko` and glued `hololiveDreams English Account` |
| YouTube | `nd_yt_1` | `RuntimeError` | `0/0` (blocked before feed) | `0` | `adb.py` `resolve-activity` failed on cold User 11 launch |

---

## 8. Phase 2: Feed Niche Detection Audit, Ranked Signals, and 6-Root Replay (2026-12-16)

### 8.1 Full 6-Root Ground-Truth Feed Audit
We audited every unique feed item across all 6 saved capture roots (adding `RobotApp-nsf2-fix/data/nichebench` and `RobotApp-nsf2-yt/data/nichebench` to the 4 original roots):

| App | Unique Saved Feed Items | Real VTuber Items Present | Phase 1 Hits | Missed Real VTuber Items | Off-Niche | Sparse / Ambiguous |
| :--- | ---: | ---: | ---: | :--- | ---: | ---: |
| **Instagram** | 183 | 15 (8.2%) | 14/15 (93.3%) | 1 (`fx_a4_ig_2/screen-0136` `cakalanq`, Kobo Kanaeru "HELP!!" 40M views, truncated at 43 chars) | 157 (+2 traps) | 10 (`9` `See more`-only + `1` `liveerii`) |
| **TikTok** | 146 (137 deduped) | 7 (5.1%) | 6/7 (85.7%) | 1 (`r3_tt/screen-0089` `bipsquamp`, indie VTuber, caption truncated `…more`) | 120 | 10 (no `:id/desc` or truncated) |
| **YouTube** | 52 | 5 (9.6%) | 4/5 (80.0%) | 1 (`yt_fx_4/screen-0059-ocr` `@KikiraraVivi`, Hololive FLOW GLOW, glued camelCase handle) | 47 | 0 (36 older blank Litho frames lacked OCR) |

Key finding: Phase 1 replay feed totals (`TT 3/119`, `IG 12/157`, `YT 4/47`) were low primarily because the early cold-start feeds were 85–90% lifestyle/Christmas/Miniso/Sanrio items, not because Phase 1 missed visible VTuber text. On live feeds, however, **81.0% of TikTok feed captions** (`111/137`), **89.4% of TikTok VTuber captions**, and **100% of Instagram Reels feed captions** (`89.7%` truncated at ~43 chars + `10.3%` `See more`-only initial renders) hide hashtags and talent names behind truncation.

### 8.2 Live False-Hit & Launch Bugs Fixed (Zero Paid AI)
1. **TikTok `_extract_meta()` overlay leak (`tiktok.py`)**: Geometry fallback scraped `:id/tv_upvote` (`"Doron's World reposted"`, 4/5 reposts), `:id/dvc` subtitles (causing 18+ duplicate rows), `:id/po6`, `:id/tv_label`, and `:id/ptm` into `caption`. Fixed to read `:id/desc` directly first and exclude non-caption resource IDs.
2. **TikTok `:id/psc` sound-owner misattribution (`niche_extract.py`)**: `38.1%` (`59/155`) of TikTok feed items use another creator's `original sound - <handle> by <display>`. Guarded `sig.handles` so `:id/psc` handles only enter `handles` / `primary_handle` when `<display>` matches `:id/title` (zero regressions across all 6 roots).
3. **Instagram `_extract_meta()` social-context leak (`instagram.py`)**: Live `_reels_loop` scraped `"Followed by kobokanaeru"`, `"Template from <user>"`, `"Profile picture of ..."`, and scrubber floats into `caption`. Fixed to prefer clean `reel_metadata()` and filter noise prefixes in fallback; `"Followed by ..."` is stored only in `NicheSignals.hints` (never matched as text).
4. **Cold User 11 `start_app()` launch failure (`adb.py`)**: Added explicit `MAIN`/`LAUNCHER` `resolve-activity` probing, 25s cold-user wait, and User-0 component / `am start -p` fallback strictly gated by `dumpsys package` confirming `User <id>: ... installed=true`.

### 8.3 Ranked Phase 2 Feed Signals Implemented
1. **Rank 1 — Safe 1-tap caption expansion (`feed_enrich.py`)**: Expands truncated TikTok `:id/desc` (`…more`) and Instagram `clips_caption_component` (`…` / `See more`) on unmatched items, gated by `element_is_safe_to_tap()` (never trips `GuardedScreen`, never taps write/search controls), collapses the overlay, and self-heals with `press_back()` if a tap leaves the player.
2. **Rank 2 — CamelCase splitting, auto-derived glued member roots, and OCR glyph-typo matching (`plan.py`, `creators.py`, `seedbench.py`)**: Catches `@KikiraraVivi`, `InaIsBack!AndNerissaAndKiara`, `chaninterruptsFuwawa`, `bipsquamp`, and OCR `BIBo0`/`H0l0live` without loosening gates (`FROZEN_VTUBERS_SHA256 = 8b57d8da3dc9aed256c1e5d89b114932e4c546f68fe6dfce75e6ea19b1310679`).
3. **Rank 3 — Initial-frame settle + multi-frame `merge_niche_signals()` (`feed_enrich.py`, `niche_extract.py`)**: Hydrates IG `See more`-only initial frames (`19/184`), preserves IG rotated audio tracks, and rescues late-loading TT `:id/vp6` search pills across pre/post-watch reads.
4. **Rank 4 — Zero-tap metadata expansion (`niche_extract.py`)**: Extracts IG above-author topic/search pills (`Limited Edition hololive…`, `Kobo Kanaeru Hololive Indon...`), filters `"Meta AI"` noise audio, extracts TT `:id/elt` collabs and `:id/dvc` subtitles, and extracts YT/IG/TT full-canvas `vision:ocr` text while stripping `"subscribe/follow @..."` CTA watermarks (`@itsredeofficial`).
5. **Rank 5 — Selective on-demand local RapidOCR (`feed_enrich.py`)**: Runs cached local CPU RapidOCR (`force_ocr=True`) only on unmatched sparse-caption, 16:9 landscape (`:id/jc4` `"Full screen"` / IG short video box), high-prior (`Followed by <vtuber>`), or unexpanded truncated items. Note: the installed `ch_PP-OCRv4_rec` model reads English well (`~1.4s`/frame) but omits Japanese kana (`1` hiragana, `4` katakana), so JP text stays sourced from lossless Android XML accessibility nodes.

### 8.4 Phase 2 6-Root Saved-Screen Replay (Pre-Live Probes, incl. `fx_b5_tt_10_4`, `yt_fx_5..8`)
Replaying all 6 capture roots with `tools/niche_detection_replay.py` (consecutive-frame signal merge enabled; `0` regressions, `0` false hits on all `183` newly matched items and the `20`-item hand check):

| App | Surface | Unique Items | Legacy Before | Phase 2 After | Delta | Ground-Truth Recall (Saved Feeds) | Regressions |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- | ---: |
| Instagram | Organic feed | 183 | 3 | 14 | +11 | 14/15 (93.3%; `cakalanq` truncated at 43 chars) | 0 |
| Instagram | Seed / stream | 70 | 16 | 66 | +50 | — | 0 |
| TikTok | Organic feed | 155 | 5 | 7 | +2 | 7/7 (100.0%; catches `bipsquamp` + `hololiveDreams`) | 0 |
| TikTok | Seed / stream | 120 | 45 | 118 | +73 | — | 0 |
| YouTube | Organic feed | 70 | 0 | 9 | +9 | 9/9 (100.0%; catches `@KikiraraVivi`, `@NekoExe-ch`, `@lsakiRiona`/`踊#holoive`, `@寝落の達人` Gigi Murin) | 0 |
| YouTube | Seed / stream | 44 | 6 | 44 | +38 | 44/44 (100.0%; catches `@hdoliveEnglish`) | 0 |
| **Total** | **All** | **642** | **75** | **258** | **+183** | **30/31 (96.8% on static dumps)** | **0** |

### 8.5 Adversarial Review Hardening, Live OCR Typo Fixes & Unicode YT Handles
- **Safety-stop propagation & tap precision (`feed_enrich.py`)**: Re-raises `_FATAL_STOP` (`SessionCutoff`, `NeedsHuman`, `NonRecoverableStop`, `OutsideWindow`, `LockHeld`, `AdbLinkLostError`) across settle, caption expand, collapse, recovery, and OCR; targets exact `…more` / `…` / `See more` coordinates (`caption_expand_tap_point`) to avoid `#hashtag` and `@mention` spans; validates unfiltered `com.android.systemui:` overlap; collapses TikTok inline `Hide` and IG `-30px` overlays; re-reads empty dumps before pressing Back.
- **False-hit hardening (`creators.py`, `niche_extract.py`, `instagram.py`, `tiktok.py`)**: Gates CamelCase splitting to compound-enabled brands and excludes short ambiguous tokens (`#HoloGraphic`, `#HoloTaco`, `#NetflixWatchParty`); removes ambiguous OCR roots (`suisei`, `fubuki`, `korone`, `okayu`); blocks unowned TikTok `:id/ptm` original sounds and symbol-only display names (`".."`); filters IG social-context badges (`Liked by`, `Suggested for you`); raises YT OCR canvas to `y <= 0.90h` (`BIBo0`).
- **Live RapidOCR misread recovery (`creators.py`)**: Added sans-serif `I/l` skeleton matching (`@lsakiRiona` -> `ocr:fuzzy:isakiriona`), `d -> ol/lo` / `rn -> m` / `vv -> w` ligature expansion (`@hdoliveEnglish` -> `ocr:fuzzy:hololive`), and 1-edit Levenshtein tolerance (`踊#holoive` -> `ocr:fuzzy:hololive`) strictly on `>= 8`-char VTuber roots in OCR text only (`0` false hits across `19,373` Python stdlib tokens and adversarial traps).
- **Unicode YouTube Shorts handles & stub-safe extractors (`youtube.py`, `niche_extract.py`, `seed_steer.py`, `tiktok.py`, `instagram.py`)**: Live `yt_fx_8/screen-0114-ocr.json` showed a real Gigi Murin Short by `@寝落の達人` (`You're Under Arrest 【Gigi Murin] 【MMD`) dropped because ASCII-only `@[A-Za-z0-9._-]+` left `creator=""` and stopped caption wrapping before the title. Expanded Shorts handle extraction to Unicode `@[\w.-]+`, restricted `vision:ocr` `fallback_creator` to the bottom-left strip so top-right watermarks (`@sleeping_zs`) cannot hijack creator, and replaced `self._META_*`/`self._SHORTS_META_IGNORE` with class-qualified lookups across all three apps.
- **Cold secondary-user launch (`adb.py`)**: Strips `Hidden system packages:` before checking `User 11` `installed=true`, verifies `am start -n` output before caching, and falls back to `am start -a MAIN -c LAUNCHER -p`.
- **Verification**: Targeted niche/warmup/benchmark test suite (`15` files, `492/492` tests incl. `78` Phase 2 tests in `tests/test_phase2_feed_detection.py`), offline `nichebench --no-local` (`legacy(modeled) 9/9`, `0` regressions), and 6-root replay (`258/642`, `+183`, `0` false hits) all pass.

### 8.6 Phase 2 Live-Path Hardening, Live `--feed-only` Probes & Final 6-Root Replay
- **Live-path hardening (`54135a3`, `42b701d`, `5e66dc3`)**:
  - **TikTok exact `:id/cqd` geometry (`feed_enrich.py`)**: Anchors `…more` / `…more | See original` taps to `:id/cqd` (left side when `| See original` is present, avoiding `See original`), matches expanded `Hide` `:id/cqd` sitting immediately below expanded `:id/desc.y2` (`y2 <= ty2 + 90`), skips TikTok's non-truncated Tako `" more"` button (no ellipsis and no `:id/cqd`), and excludes user-written video captions (`:id/desc`, `:id/clips_caption_*`) from `recovery.py` `CAPTCHA_WORDS` so `"puzzle"` in a video caption never false-aborts while real CAPTCHA walls remain fatal.
  - **Instagram expanded caption sheet XML (`instagram.py`, `niche_extract.py`, `feed_enrich.py`)**: Live `nd2_ig_1` revealed Instagram replaces `clips_caption_component` with a bottom caption/comment sheet exposing `<author> said <full caption>` and `"Search · <topic>"` pills in lossless XML. Now parses both directly with zero OCR, avoids false `landscape=True` on shrunk sheet videos, and closes the sheet cleanly via `press_back`.
  - **Per-item timing budget & zero-hash VTuber roots (`feed_enrich.py`, `nichebench.py`, `creators.py`, `youtube.py`)**: Added `remaining_items` budget throttling for `sample-feed 20`, cached YT `_extract_shorts_meta_with_ocr` elements to avoid duplicate RapidOCR calls, joined multi-node IG captions, added zero-hash-impact VTuber roots (`hologra`, `holoearth`, `holotori`, `holoflowglow`, `samekosaba`, `niminightmare`, `dooby3d`, `mintfantome`, `shigureui`) while keeping `FROZEN_VTUBERS_SHA256 = 8b57d8da...` identical, and dumped screens before `inspect()` in `GuardedScreen.elements()`.
- **Live `--feed-only` probes (`User 11`, Infinix X6815D, zero paid runtime AI, `0` false hits):**

| App | Probe Label | Verdict | Feed Unique (Legacy -> Pre-Enrich -> Phase 2) | Positions / Swipes / Stuck | Key Live Phase 2 Gains & Audit (`0` False Hits) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Instagram | `nd2_ig_1` | `PASS` | `0/3 -> 1/3 -> 2/3` (`66.7%`) | `20 / 19 / 3` (exposed sheet bug) | Caught `kitsuiakira` (`Kiichan 狐井アキラ`, `ocr:compound:vtuber`) & `moricalliope_official`; revealed IG caption sheet XML layout |
| Instagram | `nd2_ig_2` | `PASS` | **`1/15 -> 4/15 -> 11/15` (`73.3%`)** | **`20 / 19 / 0`** | `caption_expand` XML caught **7 new unique VTuber Reels**: `leeandlie` (AmaLee), `luminyx_vt`, `admiraltrina`, `notkessica`, `taotan_cos` (Hakos Baelz), `yumeworx` (Hakos Baelz), `youraiimi`; `shinnabuns`, `sora.sparrow`, `oodlesofeep` cleanly rejected (`0` false hits) |
| YouTube | `nd2_yt_1` | `PASS` | **`0/3 -> 1/3 -> 1/3` (`33.3%`)** | `6 / 5 / 0` | Cold User 11 `start_app` succeeded live; caught `@The_FirstTake` (`星街/THEFIRSTTAKE`, `Hoshimachi Suisei BIBBIDIBA`, `kw:hoshimachi suisei`); `@Cozypawshopp` & `@moca_bunny` cleanly rejected (`0` false hits) |
| TikTok | `nd2_tt_3` | `PASS` | **`5/13 -> 6/13 -> 6/13` (`46.2%`)** | `20 / 19 / 1` (1/1 retry) | Caught `gengchan9` (`#hoshimachisuisei #ホロライブ`), `hololive_english` (x2), `xokut_`, `ryzz_holo`, `psyquokka`; skipped Tako `" more"` (`Natalie Reynolds`), expanded anime `#roshidere`, rejected Chiikawa/Miku/K-pop/Itasha (`0` false hits) |

- **Final 6-Root Saved-Screen Replay (`tools/niche_detection_replay.py`, all 6 roots incl. `nd2_ig_1..2`, `nd2_yt_1`, `nd2_tt_1..3`, `fx_done_ig_1..3b`, `fx_done_tt_1`, `yt_fx_11..13`; `0` regressions, `0` false hits across all 47 newly matched feed items & 20-item hand audit):**

| App | Surface | Unique Items | Legacy Before | Phase 1 Baseline | Phase 2 Final | Gain vs Legacy | Gain vs Phase 1 | Regressions |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- | ---: |
| Instagram | Organic feed | 222 | 6 | 12/157 | **38** | +32 (`6.33x`) | **`3.17x`** | 0 |
| Instagram | Seed / stream | 100 | 17 | 36/39 | **94** | +77 | — | 0 |
| TikTok | Organic feed | 190 | 15 | 3/119 | **20** | +5 (`1.33x`) | **`6.67x`** | 0 |
| TikTok | Seed / stream | 147 | 61 | 117/118 | **145** | +84 | — | 0 |
| YouTube | Organic feed | 82 | 4 | 4/47 | **14** | +10 (`3.50x`) | **`3.50x`** | 0 |
| YouTube | Seed / stream | 57 | 6 | 19/19 | **53** | +47 | — | 0 |
| **Total** | **All** | **798** | **109** | **193/516** | **364** | **+255** | — | **0** |

- **Final verification & phone state**: Offline `tools/nichebench.py --no-local` exited `0` (`legacy(modeled) 9/9`, `frozen_niche_sha256: 8b57d8da...`, `0` regressions); targeted warmup/niche/recovery tests (`210/210` and `182/182` including `83` Phase 2 tests in `tests/test_phase2_feed_detection.py`) passed with `data/learned_creators.json` absent; Infinix restored cleanly to User `0`, `Asia/Jakarta`, `status.json: idle`, and free `PhoneLock` before `05:30 WIB`.
