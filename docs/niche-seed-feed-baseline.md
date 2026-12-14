# Niche seed and feed baseline

Production base `5cd9acc`, with the saved December 14, 2026 corpus. The benchmark uses the production app runners and the frozen `vtubers` terms. It runs offline by default.

```powershell
Set-Location 'C:\Users\child\PROJECTS\RobotApp-niche'
$env:PYTHONPATH = 'C:\Users\child\PROJECTS\RobotApp-niche;C:\Users\child\PROJECTS\RobotApp\.venv\Lib\site-packages'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$py = 'C:\Users\child\AppData\Local\Programs\Python\Python312\python.exe'
& $py -c 'import robotapp; print(robotapp.__file__)'
& $py tools/nichebench.py
& $py tools/nichebench.py --strict --json
& $py -m pytest -p no:cacheprovider tests/test_nichebench.py tests/test_seedbench.py tests/test_warmup_search_replay.py
```

The import resolved to this checkout. The three test files passed all 80 tests. The live guard checks used fakes.

## Offline results

`seed_ok` requires a successful search, an exact profile match from the production allowlist, and three distinct full watch events with playback evidence. The replay clock gives simulated times. A logged time is listed separately when available. Watch share divides confirmed niche watch seconds by all runner watch seconds, including unverified attempts. Feed share uses distinct items with evidence of a real feed surface. A startup VPN outage counts once, even when several traceback lines report it.

| App | Seed OK | Verified creators | Mean replay seed time | Niche watch share | Feed niche | VPN outages | Gate and guard checks |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Instagram | 0/6 | 0 | 61.8 s | 0.0/1211.6 s (0.0%) | 0/29 | 1 | 4/8 |
| TikTok | 0/6 | 0 | 198.0 s | 0.0/2121.8 s (0.0%) | 3/20 | 3 | 0/7 |
| YouTube | 1/6 | 1 | 124.0 s | 108.0/1204.4 s (9.0%) | 0/3 | 1 | 0/3 |

The run covers 27 S11 directories and 9 legacy scenarios. No S11 capture establishes three verified seed watches. The YouTube success uses the modeled legacy player. TikTok's 3 niche feed items also come from the legacy model. The combined challenge fixture counts once under Instagram and checks both Instagram and TikTok.

The JSON shows each saved frame's source path, node count, and read count. It also shows frame order, tap bounds, modeled transitions, and missing follow-up frames. A zero read count means the runner did not consume the frame. Legacy entries identify each screen state the runner read. The offline command returns 0 for a complete report. Strict mode returns 1 when a case fails.

## S11 cases

| Capture | Result | Evidence and cause |
| --- | --- | --- |
| `ig1` | Fail | The saved results lack `hololive_official`. No saved profile or player follows the search. |
| `ig2` | Fail | The capture crosses placeholder and Accounts states. No saved post-tap profile or player proves playback. |
| `ig-seed-s11a` | Fail | Account handle verification stopped the run. There is no UI frame. |
| `ig-seed-s11b` | Fail | The guard frame does not prove the exact account handle. |
| `ig-seed-s11c` | Fail | `kureijiollie` has Reel tiles in Grid. No saved creator player follows the Reels tab tap. |
| `ig-seed-s11d` | Fail | `yukihanalamy_hololive` shows a photo grid without a Reels tab. The current allowlist excludes this handle. |
| `ig-seed-s11e` | Fail | The saved profile is `yukihanalamy_hololive`. One VPN outage follows the profile read. |
| `ig-feed-s11b` | Fail | The gate scored 2 distinct reels before repeated or unreadable frames stopped the sample. |
| `ig-feed-s11c` | Fail | The replay scored 6 distinct reels before it stopped. The live gate reported 5. |
| `ig-feed-s11d` | Pass | The gate scored 20 distinct reels. None matched the frozen niche terms. |
| `igfeed1` | Pass | The first frame shows a reel. The following blank does not add an item. |
| `igfeed2` | Pass | Blank frames and app controls do not add any items. |
| `tt-health-baseline` | Fail | The directory is empty and has no matching log. The cause is unknown. |
| `tt-health-s11a` | Fail | The Profile menu and Studio route do not yield an Account Check verdict. |
| `tt-health-s11b` | Fail | The profile handle matches in the log. The Studio route does not yield a verdict. |
| `tt-health-s11c` | Fail | The profile handle matches in the log. The Studio route does not yield a verdict. |
| `tt-health-ocr-s11d` | Fail | A VPN outage occurs before the first saved frame. |
| `tt-health-ocr-s11e` | Fail | The first Studio UI and OCR pair reaches the ready state. One VPN outage follows. |
| `tt-health-ocr-s11f` | Fail | Two Studio UI and OCR pairs survive. The VPN drops at Studio scroll 2, before an Account Check verdict. |
| `yt1` | Fail | The Channels chip is off screen in the saved results. No exact channel or player follows. |
| `yt2` | Fail | The results stop at autocomplete. The log records a startup VPN outage. |
| `yt-seed-s11a` | Fail | The account guard has no verified handle. |
| `yt-seed-s11b` | Fail | The You tab shows the channel name, but the exact handle is unreadable. |
| `yt-seed-s11c` | Fail | The You tab and self-channel screen do not yield the exact handle. |
| `yt-seed-s11d` | Fail | The search capture does not lead to an exact channel or player. The logged seed phase took 33.14 s. |
| `yt-seed-s11e` | Fail | The logged filter succeeded. The replay taps `@hololiveEnglish`, but the capture ends before the opened channel. The logged seed phase took 56.48 s. |
| `yt-seed-s11f` | Fail | The log records a missing You tab on cold start. No UI frame survives. |

In S11e, the YouTube OCR node has bounds `[288, 1340, 564, 1383]`. The replay taps its center at `[426, 1361]`. The intermediate filter screens use the logged tap sequence. The saved results and OCR provide the candidate, while the exact opened handle and playback remain unverified.

## Legacy cases

| Scenario | Result | Evidence and cause |
| --- | --- | --- |
| `tt_dec5_systemui_home_blocks_search` | Fail | Search recovery runs. The modeled player has no playback control. |
| `tt_live_kfv_search_button` | Fail | The search button route runs. The modeled player has no playback control. |
| `tt_play_or_perm_popup_over_search` | Fail | The replay dismisses the overlays. The modeled player has no playback control. |
| `tt_bidi_handle_and_follow_avoidance` | Fail | The handle route runs without a protected tap. The modeled player has no playback control. |
| `tt_no_typo_search_and_clear_d39` | Fail | The replay checks search input. The modeled player has no playback control. |
| `tt_dec5_vtubers_seed_profile` | Fail | The runner reports seed events. The modeled player has no playback control. |
| `yt_dec5_vtubers_channel_seed` | Pass | The fixture has an exact `@hololive` profile and three distinct Shorts with a Pause video control. |
| `ig_phrase_no_results_vs_accounts_seed` | Fail | The runner reaches a Reel viewer. The play-or-pause label does not confirm playback. |
| `ig_dec5_challenge_and_tt_captcha` | Pass | Both app challenges stop the runner before a tap. |

## December 14 live record

These figures come from the prior runs. This benchmark task did not use the phone.

| App | Seed probe | Night 1 next 20 | Day 1 session figures |
| --- | --- | ---: | ---: |
| Instagram | Zero seed watches. Search missed `hololive_official` and opened the photo-only profile. The feed gate read 20/20 real reels. | Unreported | 0/84 niche |
| TikTok | The report records three `@suisei_hosimati_hololive` seeds in about 2.5 min. Account Check remained unreadable after the second Studio scroll. | 0/20 niche | 3/82 niche, all seed items |
| YouTube | Zero seed watches. A channel filter succeeded, and a later cold start lost the You tab. | 0/20 niche | 14/30 niche |

Live watch seconds and verified live watch share were unavailable in the prior record. The VPN often dropped one to two minutes into a run. The five offline outages above count recorded incidents across the saved corpus.

## Implementation handoff

Hop: 2

The baseline and mocked guard checks are complete. All four assigned files are in the RobotApp-niche worktree for review. No commit or push was made.

1. Review the benchmark, test file, and this report. Use the command above to repeat the result.
2. Keep the fixture limits visible when interpreting the result. The S11 captures lack full seed playback and the live CLI has only mock verification.
3. Commit through the orchestrator after review. Keep the separate VPN root-cause report with its owner.
