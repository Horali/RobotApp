# Red-Team Warmup Stack Measurement

- **Timestamp:** `2026-12-17 06:10:24 WIB`
- **Elapsed:** `826.2s`
- **Branches measured:** `3`

## 1. Per-Branch Test Suite Results

| Branch | HEAD | Passed | Failed | Errors | Skipped | RT Tests (Pass/Fail) | Typecheck | Time (s) | Status |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- |
| `robotapp:feat/watch-variety` | `726faa1` | 2265 | 0 | 0 | 0 | 57/0 | N/A | 413.8 | **GREEN** |
| `robotapp:feat/devloop-email-codes` | `f63ca67` | 1368 | 0 | 0 | 0 | 38/0 | N/A | 386.7 | **GREEN** |
| `custombrowser:feat/search-plan` | `cc11be0` | 127 | 1 | 0 | 2 | 19/0 | PASS | 25.1 | **FAIL** |
| **TOTAL** | — | **3760** | **1** | **0** | **2** | **114/0** | — | **826.2** | — |

## 2. Findings Open / Closed by Severity (`docs/redteam-findings.md`)

| Severity | Open | Closed | Other (Owner/Deferred) | Total |
| --- | ---: | ---: | ---: | ---: |
| **CRITICAL** | 0 | 33 | 0 | 33 |
| **HIGH** | 0 | 53 | 0 | 53 |
| **MEDIUM** | 0 | 3 | 0 | 3 |
| **LOW** | 0 | 0 | 0 | 0 |

## 3. Cross-Branch Sync & Drift Checks

| Check | Result | Detail |
| --- | --- | --- |
| brand_files sync (feat/brand-files: CM vs RA) | **PASS** | `brand_files.py and 5 presets/brands files match RobotApp working copy (RobotApp-brandfiles)` |
| brand_files sync (phone-sync vs phone-slot-swap) | **PASS** | `brand_files.py and 5 presets/brands files match RobotApp working copy (RobotApp-slotswap)` |
| niche_core + laptop_rules sync (laptop vs shared-niche) | **PASS** | `laptop_rules.json and niche_core.py match RobotApp working copy (RobotApp-shared)` |
| brand_files.py identity (CM brand-files vs search-plan) | **PASS** | `match` |
| presets/brands/schema.json identity (CM brand-files vs search-plan) | **PASS** | `match` |

## 4. Failing Tests Detail

### `custombrowser:feat/search-plan` (`cc11be0`)
- `onboarding-runner.test.cjs::a stub run: steps, a wall that needs 'I've finished', a wall that needs a value, then done`

