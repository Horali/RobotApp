# Android Account UI Map (Space 11, Infinix X6815D Android 13)

Observed directly via `uiautomator dump` in **Space 11 (`--user 11`, `US 1`)** with VPN (`io.nekohasekai.sfa`) up and locked down. All passwords and 6-digit codes are stripped from XML fixtures under [tests/fixtures/accounts/](../tests/fixtures/accounts/).

---

## 1. Google Account Setup (`google-add`, for YouTube & Gmail)

| Step | Screen | Fixture | Stable Markers (`text` / `content-desc` / `resource-id`) | Next Action | `--dry-run` Stop |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | Settings Accounts | [google_settings_accounts.xml](../tests/fixtures/accounts/google_settings_accounts.xml) | `Users & Accounts `, `Signed in as US 1`, `Add account` (`android:id/title`) | Tap `Add account` | — |
| 2 | Account Type Picker | [google_account_type_picker.xml](../tests/fixtures/accounts/google_account_type_picker.xml) | `Add An Account `, list row `Google` (`android:id/title`) | Tap `Google` | — |
| 3 | Email Entry | [google_email_form.xml](../tests/fixtures/accounts/google_email_form.xml) | `Sign in` (`id=headingText`), field `id=identifierId` (WebView inside `com.google.android.gms:id/minute_maid`) | Wait past `Checking info…`, tap `identifierId`, dismiss keyboard modal if shown, `type_text(email)`, tap `Next` | — |
| 4 | Password Entry | [google_password_form.xml](../tests/fixtures/accounts/google_password_form.xml) | `Welcome` (`id=headingText`), target email text, `Show password` (`id=selectionc1`), `EditText` (`password="true"`), footer `Next` | Tap `EditText` (index `0`), dismiss keyboard modal, `type_secret(..., index=0)` | **Stop before tapping `Next`** (`google_password_form:Next`) |
| 5+ | Post-Password / Terms / Services | *live check* | `Verify it`, `I agree`, `Backup to Google Drive`, `Account sync` / `Remove account` | Poll Gmail code if email OTP; accept `I agree`; toggle Backup/Location OFF -> `Accept`; confirm via `dumpsys account`; open Gmail once for notification readiness | — |

Notes:
- Google's WebView `password="true"` `EditText` carries no `text`, `content-desc`, or `resource-id` and may report empty `focused_text()` even after typing succeeds. Verify progression after `Next` rather than rejecting `type_secret` prematurely.
- Space 11 already holds `horalixscripts7@gmail.com`, so multi-account coexistence is expected. Never touch or remove it.

---

## 2. YouTube (`com.google.android.youtube`)

YouTube reads its signed-in identity from Android's `AccountManager` in Space 11. Because `horalixscripts7@gmail.com` stays in `AccountManager` and Incognito mode provides a clean logged-out state without wiping other accounts, YouTube `logout` uses **Incognito** and `login` switches off Incognito / selects the target email in `Accounts`.

| Flow | Step | Screen | Fixture | Stable Markers | Next Action | `--dry-run` Stop |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| Logout | 1 | Signed-in Home | [youtube_home.xml](../tests/fixtures/accounts/youtube_home.xml) | `desc="YouTube"` (`id=youtube_logo`), bottom nav `desc="You"` (`y >= 80%`) | Tap bottom `You` tab | — |
| Logout | 2 | You Tab | [youtube_you_tab.xml](../tests/fixtures/accounts/youtube_you_tab.xml) | Top-left clickable `desc="Accounts"` (`[36,120][406,240]`), `desc="Settings"` (`id=menu_item_view`) | Tap `desc="Accounts"` | — |
| Logout | 3 | Accounts Sheet | [youtube_accounts_sheet.xml](../tests/fixtures/accounts/youtube_accounts_sheet.xml) | `text="Accounts"` (`id=title`), `desc="Add account"` (`id=add_account`), header `id=email`, `Turn on Incognito` (`id=footer_text`, above `Manage accounts`) | Wait 2s for sheet layout, tap `Turn on Incognito` | **Stop before `Turn on Incognito`** (`youtube_accounts_sheet:Turn on Incognito`) |
| Logout | 4 | Incognito Home | [youtube_incognito_home.xml](../tests/fixtures/accounts/youtube_incognito_home.xml) | Bottom bar `text="You're incognito"` (`id=text`), `desc="Turn off Incognito"` | Verify incognito banner | — |
| Login | 1 | Ensure Google Account | — | `account_in_space(phone, user, email)` | If missing, run Google `google-add` (`--dry-run` stops at `google_password_form:Next`); close fullscreen [youtube_premium_promo.xml](../tests/fixtures/accounts/youtube_premium_promo.xml) (`Close`) before tapping `You` | `google_password_form:Next` if missing |
| Login | 2 | Exit Incognito | [youtube_incognito_you.xml](../tests/fixtures/accounts/youtube_incognito_you.xml) | `text="Turn off Incognito"` (`id=button`), `You're incognito` | Tap bottom `You`, then tap `Turn off Incognito` | **Stop before `Turn off Incognito`** (`youtube_incognito_you:Turn off Incognito`) |
| Login | 3 | Select Email Row | [youtube_accounts_sheet.xml](../tests/fixtures/accounts/youtube_accounts_sheet.xml) | `Accounts` (`id=title`), active header `id=email`, list items / `Add account` | Open `You -> Accounts`. If active `id=email` != target `email`, tap target email / channel row and wait for switch banner ([youtube_after_incognito_off.xml](../tests/fixtures/accounts/youtube_after_incognito_off.xml)) | **Stop before tapping target account row** (`youtube_accounts_sheet:select_account`) |
| Signup | 1 | Create Channel | *captured in live 4b* | On `You` tab or `Accounts` sheet: `Create a channel`, then modal `How you'll appear` / `Create channel` | Ensure Google account present, switch to `email`, tap `Create a channel`, set Name/Handle if shown, tap `Create channel` | **Stop before `Create channel`** (`youtube_create_channel:Create channel`), or `google_password_form:Next` if email is not in Space 11 |

---

## 3. TikTok (`com.zhiliaoapp.musically` v48.0.4)

| Flow | Step | Screen | Fixture | Stable Markers | Next Action | `--dry-run` Stop |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| Logout | 1 | Profile Tab | [tiktok_profile_tab.xml](../tests/fixtures/accounts/tiktok_profile_tab.xml) | Handle `id=taw` (`@vtubersclips70`), `desc="Profile menu"` (`[954,132][1056,240]`) | Dismiss Play sheet (`Dismiss update dialog`) without restarting app; poll for `desc="Profile menu"`, tap it | — |
| Logout | 2 | Profile Drawer | [tiktok_profile_menu.xml](../tests/fixtures/accounts/tiktok_profile_menu.xml) | `Settings and privacy` (`id=lsw`), `Balance`, `Your QR code`, `TikTok Studio` | Tap `Settings and privacy` | — |
| Logout | 3 | Settings & Privacy | [tiktok_settings_privacy.xml](../tests/fixtures/accounts/tiktok_settings_privacy.xml) | Heading `Settings and privacy`, `Account`, `Security & permissions` | Scroll down (`swipe_up`) until `Log out` appears | — |
| Logout | 4 | Settings Bottom | [tiktok_settings_bottom.xml](../tests/fixtures/accounts/tiktok_settings_bottom.xml) | `Login`, `Switch account`, `Log out` (`[24,1998][1056,2175]`), version text | Tap `Log out` | — |
| Logout | 5 | Logout Confirm | [tiktok_logout_dialog.xml](../tests/fixtures/accounts/tiktok_logout_dialog.xml) | `Are you sure you want to log out?` (`id=abx`), `Log out`, `Cancel` | Dismiss `Save login info` -> `Not now` if shown; tap `Log out`; poll up to 25s | **Stop before final `Log out`** (`tiktok_logout_dialog:Log out`) |
| Login | 1 | Welcome Back / Landing | [tiktok_welcome_back.xml](../tests/fixtures/accounts/tiktok_welcome_back.xml) | `Welcome back` (`id=zm_`), `Log in` (`id=zma`), `Add another account` (`id=zmc`), `Don’t have an account? Sign up` (`id=oaa`) | Tap `Add another account` (never cached profile `Log in`); dismiss Google One-Tap with `Back` | — |
| Login | 2 | Login Choice | [tiktok_login_choice.xml](../tests/fixtures/accounts/tiktok_login_choice.xml) | `Log in to TikTok`, `Use phone / email / username`, `Continue with Google` | Tap `Use phone / email / username` | — |
| Login | 3 | Phone Tab (default) | [tiktok_login_phone_tab.xml](../tests/fixtures/accounts/tiktok_login_phone_tab.xml) | Header `Log in`, tabs `Phone` & `Email / Username`, `Phone number` | Dismiss Emoji Keyboard modal (`Agree And Continue`), tap `Email / Username` tab (`y < 420`) | — |
| Login | 4 | Email Tab | [tiktok_login_email.xml](../tests/fixtures/accounts/tiktok_login_email.xml) | Selected tab `Email / Username`, field `Email or username`, `Continue` (`id=fvg`) | Dismiss Emoji Keyboard modal, type `email`, hide keyboard, tap `Continue` | — |
| Login | 5 | Password or Verify | *live / existing flow* | `Password` / `Forgot password`, or `Verify it's really you` -> `Password`, or `Verify email` / `Resend code` | Type `secret` (if Password) or poll Gmail 6-digit OTP | **Stop before `Log in` / `Next`**, or **stop before 6th OTP digit** (`tiktok_code_form:6digit_auto_submit`) |
| Signup | 1 | Sign Up Choice | [tiktok_signup_choice.xml](../tests/fixtures/accounts/tiktok_signup_choice.xml) | `Sign up for TikTok`, `Use phone or email`, `Already have an account? Log in` | From landing tap right side (~78–86%) of `Don't have an account? Sign up`, then tap `Use phone or email` | — |
| Signup | 2 | Birthday Gate (when shown) | *SeekBar wheels (`Month picker`, `Year picker`)* | `your birthdate` or `desc="Month picker"` | Dial `year <= 2004`, tap `Continue`. Note: Space 11 skipped straight to step 3 once already initialized. | — |
| Signup | 3 | Phone Tab (default) | [tiktok_signup_phone_tab.xml](../tests/fixtures/accounts/tiktok_signup_phone_tab.xml) | Header `Sign up` (`id=py0`), tabs `Phone` & `Email`, `Phone number` | Tap `Email` tab (`y < 450`) | — |
| Signup | 4 | Email Tab | [tiktok_signup_email_tab.xml](../tests/fixtures/accounts/tiktok_signup_email_tab.xml) | Header `Sign up`, field `Email address`, `Continue` (`id=fvg`), `@gmail.com` chips | Dismiss Emoji Keyboard modal, `type_text(email)`, hide keyboard, tap `Continue` | — |
| Signup | 5+ | Code / Password / Nickname | [tiktok_signup_code_form.xml](../tests/fixtures/accounts/tiktok_signup_code_form.xml) | `Check your email`, `Resend code`, 6-digit OTP box (`[96,700][984,840]`), password creation, nickname/username | Live: poll Gmail notifications -> Gmail UI Inbox sync/read/delete, type 6-digit OTP, then password & nickname | **Stop at code screen** (`tiktok_signup_code_form`) or **before final `Sign up` / `Confirm`** |
| Signup | 6 (if flagged) | Phone-Number Wall | [tiktok_signup_phone_wall.xml](../tests/fixtures/accounts/tiktok_signup_phone_wall.xml) | `For security purposes, link your phone number to your account.`, `Enter your phone number`, country picker `id=r_l` (`US +1`), `Continue` (`id=fvg`) | Default: stop immediately with `NeedsHuman`. With `--use-fallback-phone`: pick country/prefix from `.env`, type number, tap `Continue`, ask SMS `--code` | **Stop before `Continue`** (`tiktok_signup_phone_wall:Continue`) |

### 3.1 TikTok "Continue with Google" (Signup, Login & Switch)

Use this path when a brand's Gmail is added **by hand** as an Android Google account inside the target user space (`User N`). The robot never fetches or types a password in this flow.

#### Preparing a Space by Hand for Google Sign-In

1. Make sure the user space (`User N`) has its proxy VPN up with lockdown enabled.
2. Switch to `User N` on the phone and open **Settings > Passwords & accounts (or Users & Accounts) > Add account > Google**.
3. Sign in to the brand's Gmail account by hand on the phone (turn off Google Drive backup / location if prompted).
4. Return the phone to `User 0` (`Asia/Jakarta`, lock free).
5. Confirm Android lists the Gmail in `User N` (read-only): `adb -s <infinix-serial> shell dumpsys account` should show `Account {name=<gmail>, type=com.google}` under `User UserInfo{N:...}`.
6. Optional: set `email_type: "google-signin"` on the TikTok entry in the brand/account record (`Registry.link_account_email(..., email_type="google-signin")` or Chameleon email record) so `--method auto` selects Google automatically.
7. Run a safe dry-run first, then the live command (outside `05:30-10:00 WIB`, inside `10:00-23:30 WIB`):
   - Dry-run signup: `robot account signup --app tiktok --user N --email <gmail> --method google --dry-run`
   - Live signup: `robot account signup --app tiktok --user N --email <gmail> --method google`
   - Dry-run / live login: `robot account login --app tiktok --user N --email <gmail> --method google [--dry-run]`
   - Switch active account: `robot account switch --app tiktok --user N --email <gmail> --method google [--dry-run]`

#### Screen Map & Safety Guards

| Step | Screen | Fixture | Action | Guard / `--dry-run` Stop |
| :--- | :--- | :--- | :--- | :--- |
| 0 | Read-only space check | *`dumpsys account`* | Verify `<gmail>` exists in `User N` before entering space or launching TikTok | Missing Gmail -> `NeedsHuman` (`before_submit=True`): `"add the Gmail by hand in Settings > Accounts of user N"`. `@devloop.store` rejected. |
| 1 | Auth Choice | [tiktok_signup_choice.xml](../tests/fixtures/accounts/tiktok_signup_choice.xml), [tiktok_login_choice.xml](../tests/fixtures/accounts/tiktok_login_choice.xml) | Navigate from `Welcome back` / wrong mode if needed, tap `Continue with Google` | Never runs `ensure_gmail` auto-add or password lookup |
| 2 | GMS Intro Sheet (optional) | [tiktok_gms_signin_sheet.xml](../tests/fixtures/accounts/tiktok_gms_signin_sheet.xml) | Live: tap `Continue` (`id=continue_button`) | `--dry-run`: **stop before `Continue`** (`tiktok_google_intro:Continue`) |
| 3 | GMS Account Chooser (1 or 2+ accounts) | [tiktok_gms_chooser_one_account.xml](../tests/fixtures/accounts/tiktok_gms_chooser_one_account.xml), [tiktok_gms_chooser_two_accounts.xml](../tests/fixtures/accounts/tiktok_gms_chooser_two_accounts.xml) | Match row by exact email token (`_EMAIL_RE`); live: tap matching row | **Wrong-account guard**: never tap another account or `Add another account`; stop with dump if missing. `--dry-run`: **stop before tapping row** (`tiktok_google_chooser:select_account`) |
| 4 | Google OAuth Consent / Single-Account Card | [tiktok_gms_consent.xml](../tests/fixtures/accounts/tiktok_gms_consent.xml) | Verify displayed email matches `<gmail>` (refuse ambiguous multi-account cards); live: tap `Continue` / `Allow` / `Continue as ...` | `--dry-run`: **stop before consent tap** (`tiktok_google_consent:<button>`) |
| 5 | Existing Account vs New Signup | *feed / profile / birthday / nickname* | Signup: complete adult birthday + nickname/username, or report `tiktok_google_existing_account` if Google already had a TikTok account. Login: read `@handle` | Login **never creates a new account** (stops with `NeedsHuman` `google_login_no_account` if TikTok opens signup birthday/nickname). CAPTCHA, SMS, `"Verify it's you"`, password/code walls, or unknown screens (>35s) stop and save a sanitized incident dump |

> **Instagram note:** Instagram has **no Google sign-up or login** (Facebook, email, or phone only). Keep email + code (`GmailCodeReader` / `_poll_gmail_notification_code` for Gmail, or `DevloopCodeReader` for `@devloop.store`); passing `--app instagram --method google` is rejected.

> **Picker safety rule:** The Google account picker matches the brand's **exact** Gmail address via `_EMAIL_RE` token extraction. It never taps the first account in the list and stops with a sanitized incident dump if the exact address is missing.

---

## 4. Instagram (`com.instagram.android`)

| Flow | Step | Screen | Fixture | Stable Markers | Next Action | `--dry-run` Stop |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| Logout | 1 | Logged-in Feed / Profile | [instagram_initial.xml](../tests/fixtures/accounts/instagram_initial.xml), [instagram_profile_logged_in.xml](../tests/fixtures/accounts/instagram_profile_logged_in.xml) | `reels tray container` (feed); `desc="Options"`, `Edit profile`, `Share profile` (profile) | Tap bottom `Profile` (`id=profile_tab`), wait for profile, tap `desc="Options"` | — |
| Logout | 2 | Settings & Activity | [instagram_settings_menu.xml](../tests/fixtures/accounts/instagram_settings_menu.xml) | Heading `Settings and activity`, `Your account` | Scroll down (`swipe_up`) until `Add profile` + `Log out` appear | — |
| Logout | 3 | Settings Bottom | [instagram_settings_bottom.xml](../tests/fixtures/accounts/instagram_settings_bottom.xml) | `Login`, `Add profile`, `Log out` (`[0,2196][1080,2340]`) | Tap `Log out` | — |
| Logout | 4 | Logout Confirm & Spinner | [instagram_logout_dialog.xml](../tests/fixtures/accounts/instagram_logout_dialog.xml), [instagram_after_logout.xml](../tests/fixtures/accounts/instagram_after_logout.xml) | `Log out of your account?` (`id=igds_headline_headline`), `Log out` (`id=primary_button`), `Cancel` (`id=negative_button`); spinner shows `Cancel` | Handle `Save your login info?` -> `Not now` if asked; tap `Log out`; **poll up to 40s past `Cancel` spinner** | **Stop before final `Log out`** (`instagram_logout_dialog:Log out`) |
| Login | 1 | Cached Logged-Out Screen | [instagram_logged_out.xml](../tests/fixtures/accounts/instagram_logged_out.xml) | `Instagram from Meta`, `Continue`, `Use another profile`, `Create new account` | Tap `Use another profile` (never `Continue`). Wait/poll and press `Back` whenever `com.google.android.gms` credential picker opens on top | — |
| Login | 2 | Login Form | [instagram_login_form.xml](../tests/fixtures/accounts/instagram_login_form.xml) | `Username, email or mobile number`, `Password`, `Log in`, `Create new account` | Clear any pre-filled username (`vtubersclips90`), type `email` (`index=0`), verify field matches `email`, `type_secret(..., index=1)`, hide keyboard | **Stop before tapping `Log in`** (`instagram_login_form:Log in`) |
| Signup | 1 | Phone Gate (default) | [instagram_signup_phone.xml](../tests/fixtures/accounts/instagram_signup_phone.xml) | `What's your mobile number?`, `Mobile number`, `Next`, `Sign up with email` | Tap `Sign up with email` (never enter a phone number) | — |
| Signup | 2 | Email Entry | [instagram_signup_email.xml](../tests/fixtures/accounts/instagram_signup_email.xml) | `What's your email?`, `Email`, `Next`, `Sign up with mobile number` | Dismiss Emoji Keyboard modal, type `email` (`index=0`), verify field, tap `Next` | — |
| Signup | 3+ | Code / Password / Birthday / Username / Terms / Onboarding | [instagram_signup_code_form.xml](../tests/fixtures/accounts/instagram_signup_code_form.xml), [instagram_signup_password.xml](../tests/fixtures/accounts/instagram_signup_password.xml), [instagram_signup_birthday.xml](../tests/fixtures/accounts/instagram_signup_birthday.xml), [instagram_signup_username.xml](../tests/fixtures/accounts/instagram_signup_username.xml), [instagram_signup_terms.xml](../tests/fixtures/accounts/instagram_signup_terms.xml) | `Enter the confirmation code`, `Create a password`, `Save your login info?`, `What's your birthday?`, `What's your name?`, `Create a username`, `Agree to Instagram's terms` (`I agree`), `Add a profile picture` | Live (300s wizard deadline): read fresh Gmail 6-digit code -> type `secret` -> `Not now` on Save login -> adult birthday (`year <= 2004`) -> name/username -> tap `I agree` -> skip `Add a profile picture` onboarding | **Stop at code screen** (`instagram_signup_code_form`) if inbox unreadable, else **before `I agree`** (`instagram_signup_terms:I agree`) |

---

## 5. Key Cross-App Differences

1. **System Overlay Timing**:
   - **TikTok** triggers Play's `"TikTok needs to download additional files"` sheet (`com.android.vending`, `"Dismiss update dialog"`). Dismissing it returns to the existing TikTok activity; calling `start_app` afterward restarts TikTok to Home Feed.
   - **Instagram** triggers a blank/chooser `com.google.android.gms` overlay when tapping `Use another profile` (and `Use another profile` returns a pre-filled cached username such as `vtubersclips90` that must be cleared before typing). Always wait past / press `Back` only when `fore_app != "com.instagram.android"`.
   - **Google / Facemoji Keyboard**: Fresh spaces display Facemoji Keyboard's privacy modal when an `EditText` takes focus (`"Agree And Continue"` / `"Close"`). Dismiss it before typing.
2. **Logout Mechanism & Timing**:
   - **Instagram** shows a 5–30s network spinner (`Cancel` button in [instagram_after_logout.xml](../tests/fixtures/accounts/instagram_after_logout.xml)) after tapping final `Log out`. Force-stopping during that spinner aborts logout cleanly on the server/client and leaves the user signed in.
   - **TikTok** asks a `Save login info?` prompt (`Not now`) and shows a confirmation bottom sheet ([tiktok_logout_dialog.xml](../tests/fixtures/accounts/tiktok_logout_dialog.xml)), then lands on `Welcome back` ([tiktok_welcome_back.xml](../tests/fixtures/accounts/tiktok_welcome_back.xml)) with `Add another account`.
   - **YouTube** shares Android's Space-level `AccountManager`; Space 11 keeps `horalixscripts7@gmail.com`, so logout toggles **Incognito** (`You -> Accounts -> Turn on Incognito`).
3. **Clickable Labels Inside Links / Buttons**:
   - TikTok `"Don’t have an account? Sign up"` (`id=oaa`) is one clickable `TextView`; tapping its center opens `Log in` or fails to open `Sign up`. Tap the right side (~78–86% of its bounds) to hit the `Sign up` span.
4. **Auto-Submit Verification Codes**:
   - TikTok's 6-digit email verification screen (`Resend code`) auto-submits immediately upon entering digit 6, whereas Instagram requires pressing `Next` after typing the 6-digit confirmation code. In `--dry-run`, stop at the code screen without typing the 6-digit code.
5. **Android `mssdk` Phone Wall vs Laptop Chameleon Sign-Up**:
   - TikTok Android's security SDK (`mssdk`) scores `SIM_STATE_ABSENT`, shared datacenter/VPN IPs, pre-existing device accounts (`Welcome back`), repeated email OTPs, and `com.github.uiautomator` IME activity aggressively during native **sign-up**. Prefer creating new TikTok accounts on the laptop in Chameleon, then running `robot account login` / `robot account switch` on the phone. Keep `ROBOT_FALLBACK_PHONE_*` in `.env` with `--use-fallback-phone` only when manually completing SMS verification.

---

## 6. Gmail UI OTP Fallback, Chameleon Auto-Lookup & Account Switching

- **Gmail UI OTP Fallback (`GmailCodeReader.poll_fresh_code`)**: Polls `dumpsys notification` first (using `android.textLines` + `android.subText`, `3+3` split OTP regex, and `_CONSUMED_CODES`). If background push stays silent for a secondary Space account, opens `com.google.android.gm`, switches via `selected_account_disc_gmail`, pulls down to sync Primary Inbox, opens matching unread OTP mail, deletes it (`com.google.android.gm:id/delete`), and returns via `press_back()` to preserve the caller's deep activity stack.
- **Chameleon Auto-Lookup & `--ensure-gmail`**: Passing `--email` or `--profile-id` looks up linked Gmail/platform secrets in Chameleon automatically (blocking protected GTA 6 Clips profiles and emails). Before `login` or `switch` (unless `--no-ensure-gmail` is passed), `cmd_account` automatically adds any missing `@gmail.com` to the Space and primes Gmail Inbox so OTP codes are always readable.
- **Account Switching (`robot account switch` / `--switch`)**: Logs out any different active session (or returns `already_logged_in` without consuming a daily login try if `--expected-handle` matches), then signs into the target account (`--app tiktok|instagram|youtube|all`).

---

## 7. Reliability & UI Pitfalls Fixed (2026-12-07)

1. **Bounded UI RPCs (`95e7b71`)**: All `U2Screen` actions (`tap`, `long_press`, `type_text`, `type_secret`, `set_text`, `clear_field`, `press_back`, `hide_keyboard`, `swipe_curve`, `screenshot`, `size`, `clipboard`, `focused_text`) use `_within(ACTION_TIMEOUT=30s)` so hung uiautomator2/ADB calls raise `TimeoutError` instead of freezing. Pre-submit `before_submit=True` marking protects daily `account_tries_today` limits.
2. **TikTok `ViewPager` Off-Screen `EditText` (`6f5f90e`, `c2b84f8`)**: On `Phone | Email`, Page 0 (`Phone`) stays alive off-screen at `instance=0` with `focused=True`. `U2Screen._editable` filters `visibleBounds`/`bounds` against `size()` to pick only on-screen fields (preferring `focused=True` for `index=0`), and `_guard_not_phone_tab` aborts before submit if `Phone` becomes active.
3. **`EMAIL_FORM` Substring Match (`5af98c6`, `546572b`)**: `"Use phone / email / username"` contains lowercase `"email / username"`. `login_account` now waits for `_is_email_login_form` (rejecting `"Use phone / email / username"`), requires the `"Use phone / email / username"` / `"Log in with email"` button before `_tap_any`, widens `_tap_any` to 10 retries, and excludes `"use phone"` / `"learn more"` inside `_type_into_field`. Unknown-email login stops cleanly on `"Account doesn’t exist"`.
4. **Play Store Overlays & Signup Landing (`9b578d5`, `4cf162e`, `974e2cf`)**: `_tap_any` and `_type_into_field` invoke `_dismiss_play_sheet(package, elements=...)` (force-stopping `com.android.vending` and retrying once on interruption); `login_account` switches from `"Sign up for TikTok"` (`Already have an account? Log in`) via `_tap_login_entry`.
5. **YouTube Premium Promo & Instagram Onboarding (`507aeb9`, `8f1bdad`, `78168ca`)**: YouTube dismisses fullscreen [youtube_premium_promo.xml](../tests/fixtures/accounts/youtube_premium_promo.xml) before opening `You`; Instagram extends the signup wizard deadline to `300s`, skips post-signup `"Add a profile picture"`, scrubs split 1-char-per-box OTPs, and retries `set_text` before `send_keys`.
