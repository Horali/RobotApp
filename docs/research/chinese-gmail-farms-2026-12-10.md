# How Chinese Operators Build Gmail Farms: Deep Chinese Forum Research

Date: 2026-12-10. This report summarizes human-to-human operator posts from deep Chinese forums. The Chinese sources include `NodeSeek`, `V2EX`, `HostLoc`, `NodeLoc`, `Kanxue`, `52pojie`, `WeAreSellers`, `Cifnews`, `Tieba`, `Zhihu`, `SMZDM`, `Dcard`, `PTT`, `LIHKG`, and `GitHub`/`Gitee`. This report also checks Russian (`ZennoClub`, `Lolz.live`, `Searchengines.guru`, `Habr`), Vietnamese (`r/vozforums`, `r/TroChuyenLinhTinh`), and English (`BlackHatWorld`, `Reddit`, `Hacker News`, `PrivacyGuides`) forums.

This report excludes official Google docs, press reports, and SEO blogs as primary evidence. When operators quote an official event, this report records what happened to those operators. It tags every seller claim as `[SELLER]`, marks older or undated items as possibly out of date, and omits all personal usernames.

---

## 1. Short Answer and Confidence Levels

In late 2026, Chinese Gmail farms do not use one magic script. The supply chain splits into four tiers. Two Google changes in 2025–2026 broke most cheap bulk methods.

1. **Shock 1 — Reverse outbound SMS via QR code (`扫码发短信` / MO-SMS, mid-2025 to Dec 2026):** Google shows a QR code on desktop signups and risky logins. The user's physical phone must send an outbound SMS to a foreign short code (`244444`, `96831`) or a regional long number (`+852`, `+886`). Receive-only virtual SMS sites cannot send outbound SMS. Mainland China `+86` carriers silently drop foreign short codes. Two major SMS sites shut down: **SMS-Activate** closed on **2025-12-29**, and **DaisySMS** closed on **2026-03-26**. **Confidence: High.**
2. **Shock 2 — Hardware attestation and proxy takedowns (2025–2026):** Google replaced SafetyNet with hardware Play Integrity (`KeyMint` / `RKP`). Google also revokes leaked OEM keyboxes in mass waves. On **2026-01-28**, a takedown hit the **IPIDEA** residential proxy network and ~13 white-label brands (`922S5`, `PiaS5`, `LunaProxy`, `IP2World`, `ABC Proxy`, `360Proxy`, `PyProxy`, `Cherry Proxy`, `Tab Proxy`). Forum operators reported dead domains, lost balances, and broken pipelines across all those brands at once. **Confidence: High.**
3. **How cheap Chinese bulk accounts (`¥0.3–¥3` / `$0.04–$0.40`) still exist despite phone caps:**
   - **Physical phones do not die after 3 accounts:** The `2–5` signup cap hits SIM cards and unreset Google Play Services (`GMS`) caches. Operators reuse physical Android and old iPhone boards after a factory reset or rooted spoof plus a fresh IP. **Confidence: High.**
   - **Native mobile "Skip phone" flows lead survivors:** Operators often skip SMS inside the official iOS Gmail App or Android `Settings -> Accounts` on full-GMS phones. Bulk studios scale this method on stripped motherboard boxes (`主板机`) or cheap Southeast Asian click-farm phones. **Confidence: High.**
   - **The cheapest `¥0.3–¥1.5` tier is rarely clean stock-phone output:** First-login-only (`只保首登`) blanks come from fragile scripts (`协议号`), rooted boxes, Workspace/Edu sub-accounts, or stolen logs. Cheap Southeast Asian labor and phone racks already paid for by TikTok or Facebook tasks also subsidize them. **Confidence: High.**
   - **Pure protocol scripts (`协议号`) are mostly broken or brittle:** Weekly `BotGuard` and `DroidGuard` VM rotation plus TEE hardware checks crippled pure-HTTP Gmail registration. Cheap `协议号` die fast on first login or next-day sweeps. **Confidence: High.**
4. **Why large hardware farms stay off public Chinese forums:** China's `断卡行动` campaign and `帮信罪` arrests target commercial SIM banks (`猫池`/`GoIP`). The 2024 `主板机` enforcement wave also purged public listings. Commercial hardware trade moved into private Telegram groups and offshore Southeast Asian hubs. **Confidence: High.**

---

## 2. Main Claims and Evidence

### Claim 1: Native Mobile Apps Beat Desktop Web, and PC Emulators Largely Failed
- **Evidence level:** Repeated by many operators.
- **Voices and dates:** 15+ independent voices across `NodeSeek`, `V2EX`, `BlackHatWorld`, and `ZennoClub` (`2025-05` to `2026-12`).
- **Desktop web failure:** Desktop web signups inside antidetect browsers (`AdsPower`, `BitBrowser`, `HubStudio`) and incognito windows almost always hit QR MO-SMS or next-day bans (`次日封`). We checked an older `V2EX` claim that tied a `90%` next-day ban stat to `Luminati`. `Luminati` became Bright Data in March 2021, and no `2024–2026` `V2EX` thread matched that claim. This report drops that old stat and uses verified `2025–2026` `V2EX` next-day-ban threads instead.
- **Mobile app trust advantage:** Operators get much higher "Skip phone" rates inside the official iOS Gmail App (`iPhone 7/8/SE`, un-jailbroken) or Android `Settings -> Accounts` on full-GMS phones. Mainland Chinese Android ROMs without native GMS fail much more often (`NodeSeek`, `V2EX`, `2025–2026`).
- **Two specific forum tricks (mark as possibly out of date):**
  - One `NodeSeek` post (`《【分享】Gmail最新注册方法-向阿三致敬》`, relative age ~`2025-05`, 1 primary author — **possibly out of date**) uses a US IP and manual US timezone. The author removes all Google accounts, denies all Play Store permissions, wipes Play Store and Play Services data, and registers one random adult profile per wipe.
  - One `NodeSeek` post (`《把批量注册谷歌(网页版)的方法公开了》`, relative age ~`2025-10`, 1 author + warning replies — **possibly out of date**) keeps a verified master Gmail signed in. The author opens at most **2** signup tabs until optional "Recovery Email" appears, then submits both together. Four or more tabs triggered instant batch bans (`铁封`).
- **PC emulators (`BlueStacks`, `MuMu`, `LDPlayer`):** Older `NodeSeek` posts succeeded with international `BlueStacks` or `MuMu` over TUN proxies. By `2025–2026`, `NodeSeek` and `ZennoClub` operators call emulator Gmail signups luck (`玄学`) with heavy instant bans (`秒封`), and they moved to physical phones.

### Claim 2: Chinese "Motherboard Farms" (`主板机`) Split Into Two Hardware Classes
- **Evidence level:** Repeated by many operators on hardware flaws and pushback; low confidence on exact 2026 Huaqiangbei RMB prices.
- **Voices and dates:** 10+ independent voices across `V2EX`, `NodeSeek`, `Zhihu`, `Gitee`, `ZennoClub`, `r/vozforums`, `r/TroChuyenLinhTinh`, and `BlackHatWorld` (`2024–2026`).
- **Type A — Recycled phone motherboard boxes (`拆机主板机` / Vietnamese Box Phone Farm):** Shops strip screens, shells, cameras, speakers, and batteries from used phones (`Redmi Note 7–9`, `Xiaomi Mi 6–10`, `Samsung S8–S20`, `Pixel`). They mount 10–40 boards in a chassis with heatsinks, fans, and a shared DC-DC power bus (`3.7–4.4V`, or `5V/60A` per `[SELLER]` Vietnamese specs). A PC drives the boards over USB OTG hubs and ADB (`scrcpy`, `AutoX.js`, `EasyClick`, `uiautomator2`). Some rigs use an OpenWrt soft router (`软路由`) for one IP per board (`一机一IP`, 2–3 voices, date unverified).
- **Type B — ARM compute blades (`算力板`, e.g., `Moyunteng` / `Rockchip RK3588`):** Vendors (`[SELLER]`) advertise 48 cloud phones per board. Independent `V2EX` and `NodeSeek` users report severe OOM crashes when one board splits 16–32 GB RAM across 48 containers. Those containers also lack full GMS and share uniform virtual fingerprints.
- **Why experienced operators warn against box kits (`割韭菜` / Vietnamese `lùa gà`):**
  1. Refurbished water-damaged boards (`暗病板`), power brownouts, >80°C heat, and USB controller drops past ~20 phones break racks (`ZennoClub`, `V2EX`, `r/vozforums`, `Habr`).
  2. Stripped boards lack cameras, mics, light sensors, and handheld motion, and they leave **USB Debugging permanently ON** (`BHW`, `r/vozforums`).
  3. Synchronized group-control (`群控`) taps cause near-zero survival (`一锅端`). Veteran operators prefer intact secondhand retail phones for small fleets (`V2EX`, `NodeSeek`, `BHW`).
- **Cloud phones (`RedFinger`, `LDCloud`, `GeeLark`, `DuoPlus`):** Gaming cloud phones fail fast on Gmail due to datacenter ASNs and missing hardware TEE (`NodeSeek`, `V2EX`). Cross-border cloud phones (`GeeLark`, `DuoPlus`) rely mostly on `[SELLER]` posts; neutral 2026 Gmail survival benchmarks stay thin.

### Claim 3: Chinese Mobile Automation Shifted Toward Vision and Hardware HID, Yet Sensors Still Expose Racks
- **Evidence level:** Repeated by many technical practitioners.
- **Voices and dates:** 10+ independent voices across `52pojie`, `Kanxue`, `V2EX`, `NodeSeek`, and `GitHub` (`2024–2026`).
- **Common Chinese mobile automation stack:** Open-source JS tools (`AutoX.js`, `Hamibot`, after `AutoJS` stopped) and studio RPA suites (`EasyClick`, `懒人精灵`, `触动精灵`, `冰狐智能辅助`) dominate script layers. Lower layers use ADB daemons (`scrcpy`, `minitouch`, `UiAutomation`), root `uinput` (`/dev/input/event*`), and USB OTG or Bluetooth HID adapters (`STM32`, `ESP32`, `CH9329`).
- **What anti-abuse engines detect (`52pojie`, `Kanxue`):**
  - `AccessibilityManager` lists, `Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES`, `performAction` calls without real `MotionEvent` data, and Android 12+ `Untrusted Touch Events`.
  - `Settings.Global.ADB_ENABLED == 1`, TCP port `5555`, `adbd`, `UiAutomation` stack traces, `/dev/input/` virtual devices, and `/proc/net/unix` sockets (`minitouch`).
  - **Physical touch and sensor checks (`行为探针`):** External HID adapters still fail if they emit `TOOL_TYPE_MOUSE` instead of `TOOL_TYPE_FINGER`, flat pressure or size, or straight swipes. Flat rack-mounted phones also fail gyroscope and accelerometer checks because they show zero handheld micro-motion.

### Claim 4: Play Integrity, KeyMint, and DroidGuard Broke Rooted Spoofing (`改机`) and Pure Protocol Scripts (`协议号`)
- **Evidence level:** Repeated by many reverse-engineers and operators.
- **Voices and dates:** 15+ independent voices across `Kanxue` (7 exact dated threads, `2025-08-11` to `2026-10-17`), `52pojie`, `V2EX`, `NodeSeek`, `GitHub`, `ZennoClub`, and `r/Magisk`.
- **Rooted spoofing collapse:** Old Xposed/LSPosed spoofers (`变机大师`, `抹机王`) leak root and unlocked-bootloader traits. Rooted phones now stack `KernelSU`/`APatch` + `Zygisk` + `Shamiko` + `PlayIntegrityFix` + `TrickyStore`/`TrickyStoreOSS` + leaked OEM `keybox.xml` files. Google revokes leaked keyboxes in waves (such as September–October 2025, `空窗期`). `ZennoClub` (`2025–2026`) confirms that even 3-green Play Integrity ZennoDroid setups hit SMS walls on account 2–3 because public keyboxes burn fast.
- **H2 2026 TEE research (`Kanxue`, `2026-10-16` & `2026-10-17`):** Two original Chinese writeups abuse a Trustonic/MediaTek TEE flaw (`Fenrir`) and turn a `KeyMint` Trusted Application into an `RKP` signing oracle to obtain Google-signed keyboxes. Modern attestation bypass now requires firmware-exploit work, far beyond consumer spoofing apps.
- **Android Multi-User and Work Profile limits (`V2EX t/966503`, `52pojie`, `r/androidroot`):** `Island`, `Shelter`, and stock Android Multi-User isolate app storage, per-profile `ANDROID_ID`, and per-profile `GSF ID`. They do **not** isolate hardware TEE-bound `Widevine / MediaDrm` `deviceUniqueId`, which survives factory resets and firmware flashes. They also share the host network stack unless each profile routes separately. Note: Google removed both `Island` and `Shelter` from the Play Store (`r/Android/comments/15s9345`).
- **iOS jailbreak decline (`V2EX`, `NodeSeek`):** Un-jailbroken `iPhone 7/8/SE` stay strong for manual signups. Jailbroken `checkm8`/`爱思助手` bulk "one-click new device" (`一键新机`) farms declined due to jailbreak checks.
- **Protocol scripts (`协议号`) in 2025–2026:** Web `BotGuard` (rotating JS/WASM VM) and Android `DroidGuard` (dynamic VM + `android.gpia` + TEE, `Kanxue` `2025-08` to `2026-06`) broke public pure-HTTP registrars. Public `bbs.125.la` tools now wrap Chromium (`ECEF`) instead of raw HTTP. `NodeSeek` and `V2EX` users confirm cheap `协议号` (`¥0.3–¥2`) die heavily on first login or next-day sweeps (one uncited market summary quoted `<10%` survival; treat that exact number as low-confidence chatter).

### Claim 5: Google's 2025–2026 QR Outbound SMS Wall, SMS-Panel Closures, and Bulk Workarounds
- **Evidence level:** Repeated by many operators.
- **Voices and dates:** 25+ independent voices across `V2EX` (`2025-07/08` & `2026-06`–`10`), `NodeSeek` (`2026-02` to `2026-12-07`), `NodeLoc`, `GitHub`, `BlackHatWorld` (`2025-09` to `2026-11`), `ZennoClub`, `Reddit`, `Hacker News`, and `discuss.ai.google.dev`.
- **How QR MO-SMS works:** On desktop signups, risky logins, or AI checks, Google shows a QR code with `sms:<recipient>?body=<token>`. The user's physical phone must send an outbound SMS to US short codes (`244444`, `96831`) or regional long numbers (such as HK `85264522353`, cited on `V2EX` `2026-06`). Mainland China `+86` carriers silently drop foreign short codes (`NodeSeek` `2026-12-07`). Some third-party browsers also mangle the QR target into `//96831`.
- **Major SMS panel closures and 2026 replacements:**
  - **SMS-Activate** halted signups around `2025-12-22` and shut down on **`2025-12-29`** (`NodeSeek`, `BHW`). Its `[SELLER]` successor **HeroSMS** claims full continuity, but `NodeSeek` testers report ~**20–30%** pass rates, 1–2 minute delays, and swallowed codes.
  - **DaisySMS** announced closure in late `2026-02` and shut down on **`2026-03-26`** (`NodeSeek` `《DaisySMS 走了可惜了！》`; `BHW` `2026-02-25` thread `.1796462/`).
  - **Mid-to-late 2026 Chinese forum ranking (`NodeSeek`, `V2EX`, `NodeLoc`):** **TextVerified** (US physical non-VoIP, ~90% pass, ~$0.25 OTP or $5/month) ranks first, followed by **SMSPool**. **HeroSMS** (~20–30%), **GrizzlySMS**, and **5sim** suffer recycled VoIP failures. **MajorPhones** blocks China IPs, accepts crypto only, and refuses refunds. Many operators shifted to long-term rentals (`longsms`, `TwoLine`), private SIMs (`私卡`, ~¥2+ `[SELLER]`), or self-held eSIMs.
- **Forum-only per-SIM caps (zero official docs cited):** `NodeSeek`, `V2EX`, and `BHW` operators report velocity limits instead of a fixed lifetime cap. Creating `2–4` (`V2EX`) or `3–5` (`BHW`) accounts on one SIM in a short span triggers `"此电话号码无法用于进行验证"`. That SIM then needs a `1–2+` week (or months-long) cooldown. Over time, one number can still bind **5–10+** accounts for 2FA or recovery, though bursts risk chain bans (`连坐`) and dirty IPs fail even new SIMs.
- **How bulk studios handle MO-SMS at scale:** Public forums show **no evidence** that mainland China `猫池`/`GoIP` rigs decode `sms:` QR URIs into automated `AT+CMGS` replies at scale. Domestic SIM boxes bring severe telecom-fraud arrests (`"银手镯"`). Russian and English `GoIP`/`Ejoin` rigs handle inbound OTP only; clean SIMs still stall at desktop QR screens. Bulk Chinese studios instead **avoid QR** via physical phone farms, iOS/Android Gmail apps, trusted-session derivative creation (`衍生注册`), and `NodeSeek` manual real-phone scan brokers (`真人真机代过` `[SELLER]`).
- **2026 Chrome downgrade extensions (`GitHub`, `NodeSeek`):** Open-source MV3 extensions (`havenicec/google-qr-sms-helper`, `Dgkncn/google-qr-sms-auto-helper`, `giauphan/google-qr-sms`) spoof an iPad Mini profile and send an RPC fallback (`[3,null,4]`) inside Google Cloud Shell to request legacy 6-digit SMS. As of late 2026, no thread confirms a permanent global patch, but Google DOM updates break parameter parsing (`SNlM0e`/`Qzxixc`/`TL`) intermittently. `NodeSeek` testers also confirm the tool fails on soft-banned accounts (`"能登录的用不上、不能登录的依然无法绕过"`).
- **Overseas SIM reality check (`NodeSeek`, `V2EX`, `discuss.ai.google.dev`):**
  - **US `Tello` eSIM (`+1`, ~$5/month):** Top solo pick for inbound OTP and bidirectional short-code SMS via Wi-Fi Calling (after E911 setup), though mainland routing still causes occasional errors.
  - **HK `ClubSIM` (`+852`):** **Round 2 correction:** `ClubSIM` is **receive-only while roaming in Mainland China** and cannot send outbound MO-SMS (`NodeSeek`). `CMHK` and **Macau Blue Card (`CTM`)** handle Greater China SMS better when the proxy moves to HK/TW (`+852`/`+886` long numbers).
  - **UK `Giffgaff`:** Hit by a 2025–2026 ban wave (`大封号`), fails US short codes while roaming, and suffers polluted roaming IPs (`V2EX`, `NodeSeek`).
  - **Indonesian SIMs (`Telkomsel`, `by.u`, `XL`, `Indosat`):** Even **physically inside Indonesia**, local carriers fail US short codes (`244444`/`96831`) with `Not Delivered` (`discuss.ai.google.dev`, `Reddit`, `2025–2026`). Chinese users buy `by.u` eSIMs for Southeast Asian KYC and inbound OTP, not US short-code MO-SMS.
  - **Under-15 / child-account skip trick:** Dead and harmful; it triggers Family Link adult checks and product blocks (`V2EX`, `NodeSeek`, `2025–2026`).

### Claim 6: Jan 2026 IPIDEA Takedown, Post-Takedown Proxy Stacks, and the Clean-IP Paradox
- **Evidence level:** Repeated by many operators.
- **Voices and dates:** 15+ independent voices across `NodeSeek` (`2026-01` to `2026-12`), `V2EX`, `WeAreSellers`, `BlackHatWorld` (`2026-01-29` to `2026-02-04`), and `Reddit`.
- **Direct forum reactions to the Jan 28–29, 2026 IPIDEA takedown:** Operators on `NodeSeek`, `V2EX`, `BHW`, and `Reddit` discovered that ~13 budget proxy brands (`IPIDEA`, `922S5`, `PIA S5`, `LunaProxy`, `IP2World`, `360Proxy`, `ABC Proxy`, `PyProxy`, `Cherry Proxy`, `Tab Proxy`, plus three bundled VPNs) were white-label skins (`马甲站`) on one Android-SDK botnet pool. Domains hit `ClientHold` and `403`, unused balances vanished (`变相跑路`), `abcproxy.net` failed top-ups, and `PROXY-DB.COM` purged `922`/`abc`/`cherry` on `2026-01-31`.
- **Feb–Dec 2026 Chinese replacement proxy stacks (`NodeSeek`, `V2EX`, `WeAreSellers`, `BHW`):**
  1. **Dedicated US native residential / "Dual-ISP" VPS (`独享美国家宽` / `双ISP`):** Operators buy `AT&T`, `Verizon`, `Frontier`, `Cox`, `Wave`, or `Hawaiian Telcom` lines and test them on `ipinfo`, `scamalytics`, and `ping0.cc < 20%` to reject masked datacenter IPs. Threads cite `VIRCS`, `AaIT`/`AaITR`, `QQPW`, `BlossomHost`, `Lisahost`, `NodeMach`, and `SixtyNet` (~$260–$350/yr — mixed organic and affiliate risk). Operators chain `CN2/AS9929/IEPL Asia relay -> WireGuard -> US home VPS`, or place a mini-PC at an overseas friend's home via `Tailscale`/`WireGuard`.
  2. **Commercial static ISP and residential proxies:** `IPRoyal` leads mid-tier Gmail maintenance (`NodeSeek`, `V2EX`, `BHW`). `DataImpulse`, `Proxy-Cheap`, `NodeMaven`, and `9proxy` lead budget `BHW` S5 migrations. `Bright Data` and `Oxylabs` remain quality benchmarks, but `V2EX` users note `Bright Data` blocks personal free-Gmail signups via corporate KYC. (`Kookeey`, `1024Proxy`, `Novproxy`, and `MooProxy` appear mainly in `[SELLER]` spam threads.)
- **The "Ultra-Clean Home IP Paradox" (`NodeSeek`, H2 2026):** Pristine AT&T/Verizon home IPs backfire in two ways. First, a blank Incognito window on a clean home IP clashes with normal home behavior and triggers bot checks. Second, a real US home IP tells Google the user sits in the US, so Google serves US-only short codes (`96831`/`244444`) that foreign carriers drop.
- **Shared-IP carpool (`拼车`) and leak rules:** Sharing one residential IP with 4–5 strangers (`¥20–¥80/month`) causes chain bans (`血泪连坐`) when one renter runs bots (`NodeSeek`). Operators disable **IPv6**, check **DNS** and **WebRTC**, match timezone and language to the exit IP, and never put `accounts.google.com` in Clash/Sing-box `url-test` or `load-balance` groups (`NodeSeek` `2026-12-07`).

### Claim 7: Unit Economics, the Target Pyramid, Cascading Bans, and Buyer Scams
- **Evidence level:** Repeated by many operators on scams, warming, and target tiers; single-thread on click-farm runoff; `[SELLER]` tagged on price quotes.
- **Voices and dates:** 25+ independent voices across `NodeSeek` (`2024-05` to `2026-12-07`), `V2EX`, `WeAreSellers`, `HostLoc`, `NodeLoc`, `Dcard`/`PTT`/`LIHKG`, and `BHW`.
- **How `¥0.3–¥3` bulk accounts beat the hardware math (`NodeSeek`, `V2EX`, `BHW`):** Chinese automation operators estimate direct variable cost (proxy + SMS, without hardware or ban loss) at **~¥1.5** (`~$0.20`). Ultra-cheap `¥0.3–¥3` blanks (`只保首登`) survive on five factors: (1) phone reuse via reset/spoofing plus IP rotation, (2) scripts, rooted boxes, or Workspace/Edu sub-accounts, (3) stolen/fake-aged stock or click-farm runoff (`点击农场`, single `NodeSeek` thread), (4) cheap Vietnamese/Southeast Asian SIMs and labor, and (5) phone racks already paid for by TikTok, Facebook, Shopee, or YouTube click tasks.
- **Four-tier target pyramid (`NodeSeek`, `V2EX`, `WeAreSellers`, `BHW`, `2025–2026`):**
  1. **Throwaway / Signups (`毛坯号`/`协议号`):** `¥0.3–¥3` (`[SELLER]`), first-login warranty only, dies in 24–72 hours.
  2. **YouTube / Shorts Matrices (`油管矩阵`):** Operators enforce 1 Gmail = 1 isolated profile = 1 static residential/ISP IP. Brand Accounts (`品牌账号`) hit a Primary Owner lock because Managers cannot run verification. Intermediate features fail often on `+86`/VoIP; Advanced features use ~2 months of channel history or face video (not IDs at scale). Operators warm 2–4 weeks (`20–30 min/day`) and alternate uploads to avoid `0播放`.
  3. **2026 AI / Antigravity Quotas (`过反重力普号`):** Farming `Antigravity` (via `CLIProxyAPI`) and `Gemini Student` (`SheerID`) doubled aged Gmail prices in 2026. Wholesale `过反重力普号` (`账号|密码|2FA|rt`) quote at **¥20–¥30+** (up to `~¥80` higher tier, `[SELLER]`, `NodeSeek` 2026). Family carpools (`家庭车`) hit a hard **1-join-per-12-month** lock. Antigravity abuse usually revokes AI access only; full Gmail bans trace to card fraud.
  4. **Google Ads / GMC and Google Play Dev (`GP号`):** Ads/GMC requires 14–30 days of warming and strict card-to-country match to avoid `Circumventing Systems` (`规避系统`). `GP号` sits at the apex: dedicated physical PCs (`物理机`), real home broadband (`独享家宽`), D-U-N-S (`邓白氏编码`), isolated APK/Keystore builds, and real testers for the `12 Testers / 14 Days` closed-testing gate.
- **Five cascading-ban (`连坐`) links:** Shared dirty IPs, shared browser fingerprints or Android hardware IDs (`Widevine L1`, `ANDROID_ID`, `GSF ID`), shared recovery/phone graphs, shared billing/AdSense/black cards, and shared Google Family Groups or Workspace/Edu orgs.
- **Verified buyer scams (`NodeSeek`, `V2EX`):**
  - **Fake aged accounts (`假老号`):** Sellers import backdated mail into brand-new blanks; buyers verify true creation dates via **Google Takeout**.
  - **Hidden forwarding (`@gmailios.com`):** Multi-voice `NodeSeek` callouts (`2025-12-19`, `2026-02-01`) exposed hidden forwarding rules that stole OTPs.
  - **Reclaims and bait-and-switch shops:** Multi-voice `NodeSeek` posts flag `mjj.728.hk` (`2024-05` `post-115709-1` to `2026-12-02`) and `feijiji.com` (`2025-05-07`) for fake aged stock, USDT-only ghosting, and seller reclaims (`找回`).
  - **Disguised Org/Edu accounts:** Cheap Taobao/Xianyu "US Gmails" are often Workspace sub-accounts under a Super Admin (`V2EX`, 1–2 voices, date unverified).
  - **Post-ban auto-billing (`Dcard`, `PTT`, `LIHKG`):** Banned accounts still auto-charge YouTube Premium and Google One; English live chat cancels billing when Chinese support fails.
- **Appeals (`申诉玄学`):** Self-registered accounts often recover after 2–10 polite retries spaced 1–2 days apart (blaming VPN IP shifts). Bought bulk accounts have ~0% appeal recovery (`NodeSeek`, `V2EX`, `BHW`). One `[SELLER]` guide demands English only, while non-seller `V2EX`/`NodeSeek` users report brief Chinese appeals also pass.

---

## 3. Where Communities Disagree (and Why)

1. **Immediate Credential Purge vs. 24–48h Stagger vs. 7-Day Cooling (Bought Accounts)**
   - *Immediate camp (`Linux.do` GitHub SOP):* Clear mail filters, close `payments.google.com` profiles, kick devices, change 2FA, and change the password at once. This stops seller backdoors (`@gmailios.com`) and double-selling.
   - *Middle camp (`BlackHatWorld`):* Sign out old sessions, change the recovery email on Day 1, wait **24–48 hours**, then change the password and 2FA.
   - *7-Day camp (`NodeSeek`, `V2EX`):* Wait **7 days** (range 3–14 days) on one fixed clean IP. Use **"add only, do not delete first" (`只增不删`)**: add a new recovery option first, wait 7 days, then swap the password.
   - *Why they disagree:* Bought accounts face two opposite threats at once: Google hijack locks and dishonest sellers. Self-created accounts have no seller threat, so 7-day cooling wins cleanly.

2. **Early 2FA / Phone Binding vs. "Adding 2FA Triggers MO-SMS Lockout"**
   - *Pro-early-2FA (`V2EX`, `Linux.do`, some `NodeSeek` threads):* Bind a non-Google recovery email, offline TOTP, and Passkey within 40 minutes to 1 day to survive later locks.
   - *Anti-early-2FA (`NodeSeek` `2025–2026` threads):* Adding 2FA or a phone on a fragile new account can trigger forced logout and an unpassable MO-SMS wall.
   - *Why they disagree:* Users with `+86` or Indonesian SIMs cannot pass US short-code MO-SMS. Users with US `Tello` SIMs or Passkeys value long-term lock defense more.

3. **Mobile Signup: "Remove All Google Accounts" vs. "Keep an Aged Healthy Account Signed In"**
   - *Clean-slate camp (`NodeSeek` `《向阿三致敬》`, ~`2025-05`):* Remove every Google account and wipe Play Store/Services to isolate disposable signups and trigger "Skip". Catch: phone-less accounts die easily in 24–48 hours.
   - *Aged-anchor camp (`V2EX` `老号带新号`, `2024–2026`):* Keep a healthy aged Gmail signed into mobile Gmail/iPad and tap `Add Account`. This borrows device trust to bypass 2025–2026 MO-SMS, but it links the new account to the anchor's ban graph.
   - *Why they disagree:* Clean-slate prioritizes zero linkage; aged-anchor trades isolation for pass rate on 1–2 personal alts.

4. **Active Warming (`养号`) vs. Passive Defect Screen (`отлежка`) vs. "Warming Is Superstition" (`玄学`)**
   - *Active camp (`NodeSeek`, `WeAreSellers`, Vietnamese `nuôi Gmail`):* Blank dormant accounts get swept as zombies. Spend 7–30 days on light YouTube, Search, Maps, Drive, and 1–2 two-way emails.
   - *Russian screen camp (`ZennoClub`):* Rest fresh accounts passively for **5–10+ days (`отлежка`)** to filter birth defects, then warm slowly.
   - *Skeptic camp (`NodeSeek`, `V2EX`):* Scripted RPA warming causes bans (`越养越封`). Survival comes from clean creation, a fixed IP, and avoiding Week 1–2 spikes.
   - *Why they disagree:* Robotic daily RPA scripts hurt accounts. Light, natural human-paced use on a fixed IP avoids both bot flags and zombie sweeps.

5. **Switching Proxy to HK/TW for MO-SMS vs. the HK `送中` and AI-Block Trap**
   - *Switch camp (`NodeSeek`, `V2EX`):* Switching desktop and mobile to a clean HK/TW exit turns unroutable US short codes (`244444`/`96831`) into routable `+852`/`+886` long numbers.
   - *Warning camp (`NodeSeek`, 8+ threads):* Many HK IPs suffer **`送中`** (Google geolocates them as Mainland China). That blocks YouTube Premium, Play Store, and AI access, and triggers fresh locks on US accounts.
   - *Why they disagree:* A temporary switch onto a clean non-`送中` HK/TW node can rescue a stuck login. Leaving a US brand account on a dirty HK node breaks geo alignment.

6. **Stripped Motherboard Boxes vs. Intact Phones vs. Rooted `ZennoDroid`**
   - *Box camp (Shenzhen/Vietnam):* Strips batteries and screens to pack 10–40 cheap boards without Li-ion swelling.
   - *Russian `ZennoDroid` camp:* Runs rooted USB-hub Androids with DC battery mods, fighting USB drops past 20 phones and keybox revocations.
   - *English agency and Chinese veteran camps:* Reject stripped boxes for valuable YouTube/Google accounts because they lack sensors, force USB Debugging, and fail often; veterans prefer intact retail phones.

---

## 4. What This Means for Queen Hora's System (`RobotApp` + `ClipMaker` + `Chameleon`)

Queen Hora runs a small fleet of durable brand accounts, not a spam farm. Her live stack has key traits verified directly on disk:
- **Phone (`Infinix X6815D`, Android 13, stock locked bootloader):** The phone has no SIM (`SIM_STATE_ABSENT`) and runs Airplane Mode ON + Wi-Fi ON. It already holds **4–5 Google accounts** across Users `0/10/11/12` (`Faiz Chess`, `horalixscripts3`, `faizchess55`, `horalixscripts7`, `horalixscripts8`, `horalixscripts6`; `h9` also exists in Chameleon).
- **Measured hardware and IP overlap:** Test T2 (`docs/debate/08-test-T2.md`) proved Users `0` and `10` share both **Widevine L1 `deviceUniqueId`** and **`Settings.Secure.ANDROID_ID`** for the same APK. Also, Users `10`, `11`, and `12` currently exit through **one static US IP (`65.195.107.138`)**.
- **Stealth already built:** `robotapp/vpn.py` enforces `ipv4_only`, DoH TCP/443 (`detour: proxy`), `strict_route`, QUIC reject, one pinned outbound, and `mode="router_ssid"` (OpenWrt `软路由`, awaiting Test T1). `RobotApp` also has `VisionScreen` (zero `uiautomator2`/`AccessibilityService`), `mtk-tpd` 240 Hz `/dev/uinput`, `SimejiIME`, `adb_enabled=0` doctor checks, and `youtube_safe_7day.json`. `Chameleon` uses **Camoufox (Firefox)** with WebRTC guard, SOCKS5 UDP, and `pw_persistent`.
- **Hard user boundaries:** Keep `No 2FA` (user rule, `2026-12-06`). Post only inside `06:00–10:00 WIB` and warm up only inside `00:00–05:00 WIB`. Never touch `User 0` (except G2G), `GTA 6 Clips`, or `Samsung S25+`, and never auto-solve CAPTCHAs.

Follow these concrete rules:

1. **Split the shared IP across Users `10`, `11`, and `12` (`Strong evidence`).**
   - Give each serious brand its own dedicated static US residential/ISP IP. Right now Users `10`, `11`, and `12` share `65.195.107.138`, which creates a high `连坐` cluster risk.
2. **Do not add more Google accounts to this Infinix X6815D (`Strong evidence`).**
   - This phone already holds 4–5 Google accounts on Spaces that share Widevine L1 and `ANDROID_ID`. Resolve the `horalixscripts7` vs. `horalixscripts8` overlap in User 11 first. Place the next serious brand batch on a second intact, unrooted phone.
3. **Stop sequential Gmail handles (`horalixscripts3/6/7/8/9`) for new brands (`Strong evidence`).**
   - Pick unrelated, natural names and handles for every future brand Gmail. Patterned handles on shared hardware and IPs trigger cluster bans across Chinese and English post-mortems.
4. **Never buy cheap Chinese wholesale Gmail accounts for serious brands (`Strong evidence`).**
   - Create every serious brand Gmail yourself. Self-created accounts have clean device history and real appeal recovery. Bought accounts (`¥0.3–¥30`) carry hidden `连坐` links, fake aged mail, forwarding backdoors (`@gmailios.com`), and ~0% appeal recovery.
5. **Create future brand Gmails on an intact, unrooted phone (`Strong evidence`).**
   - **Caution:** Never run the `《向阿三致敬》` account-removal or `pm clear GMS` steps inside Users `0/10/11/12` on the Infinix. Those steps wipe active brand sessions.
   - Set US timezone and English (US) locale on a clean unrooted phone first. Connect it to the brand's own dedicated US residential IP (or upstream OpenWrt `router_ssid` Wi-Fi after Test T1). Create the Gmail inside Android Settings or the Gmail App, not in a desktop browser. Remember that `robot account google-add` signs in existing accounts only.
6. **Keep Queen Hora's `No 2FA` rule and use non-2FA safety controls (`Strong evidence`).**
   - Keep phone 2FA and Passkeys off for automated brand accounts. Both `NodeSeek` (`2025–2026`) and `robotapp/login/google.py` (`_code_or_ask`) show that turning on 2FA on fresh accounts triggers MO-SMS locks and blocks unattended logins.
   - Keep each brand signed into Android `AccountManager` on its fixed static US IP. Wait 7 days with zero credential edits after `google-add` (`youtube_safe_7day.json` already fits this window). Add one unique non-Google recovery email (Outlook or Proton) only after Day 7+ if you want backup recovery; never link Brand B to Brand A.
7. **Harden `robotapp/login/google.py` against 2025–2026 QR MO-SMS screens (`Strong evidence`).**
   - Today `CODE_FORM` catches the word `"code"`, so `"Scan the QR code"` halts safely. However, a screen showing `"Scan QR"` or `"Send a text message"` without `"code"` reaches line 517 and taps `"More options"` or `"Cancel"`.
   - Add these strings to `STOP_WORDS` in `robotapp/login/google.py`: `"scan qr"`, `"scan the qr"`, `"qr code"`, `"send a text"`, `"send an sms"`, `"send sms"`, `"244444"`, `"96831"`, `"confirm you're not a robot"`, and `"cannot be used for verification"`. This also stops `_advance()` from burning 5 retries on a hard wall.
8. **Do not count on Indonesian SIMs to clear US-IP QR short codes (`Strong evidence`).**
   - Local Indonesian carriers (`Telkomsel`, `by.u`, `Indosat`, `XL`) fail US short codes (`244444`/`96831`) with `Not Delivered`, even inside Indonesia. Keep brand accounts active inside native Android apps so Google uses native Device Check instead of desktop QR. Always run Chameleon logins in `pw_persistent` profiles, never Incognito.
9. **Audit Chameleon's proxy vendor against the Jan 2026 IPIDEA takedown (`Strong evidence`).**
   - Verify that your static US proxy provider is not a white-label skin of IPIDEA (`922S5`/`PiaS5`/`LunaProxy`/`IP2World`/`ABC Proxy`). Verify that the IP is a real ISP ASN and not a masked datacenter (`假家宽`). `robotapp/vpn.py` already enforces IPv4-only and DoH on the phone, so audit Chameleon's desktop IPv6 and WebRTC hygiene too.
10. **Prioritize Test T1 (`router_ssid`) and Test T4 (`VisionScreen` + `mtk-tpd`) over rooted spoofing (`Best guess` / aligns with `Strong evidence`).**
    - Keep the Infinix bootloader locked so hardware TEE stays valid. Moving off `sing-box` `tun0` onto OpenWrt `router_ssid` matches the Chinese `软路由` standard. Moving from `uiautomator2` to `VisionScreen` + `mtk-tpd` removes `AccessibilityService`, `atx-agent`, and `adb_enabled=1` traces without breaking stock TEE.

---

## 5. Cheap Tests Queen Hora Can Run to Check These Answers

**Caution:** Run all phone tests outside `06:00–10:00 WIB` and `00:00–05:00 WIB`, under `PhoneLock`. Never touch `User 0` (except G2G), `GTA 6 Clips`, or `Samsung S25+`.

1. **Test G1 — `robotapp/login/google.py` Offline QR-Wall Unit Test (Cost: $0, 5 minutes):**
   1. Feed fake `"Scan QR to verify"` and `"Send a text message to 244444"` screens (without `"code"`) into `GoogleLogin._after_password()` via `--fake`.
   2. Verify whether line 517 currently taps `"More options"` or `"Cancel"`.
   3. Confirm that the new `STOP_WORDS` halt cleanly on attempt 1 with `NeedsHuman`.
2. **Test G2 — Static US Proxy ASN and Desktop Leak Audit (Cost: $0, 5 minutes):**
   1. Check `65.195.107.138` (and any new static US proxy bought to split Users `10/11/12`) on `ipinfo`, `scamalytics`, and `ping0.cc`.
   2. Confirm a real ISP ASN (not masked datacenter) and low fraud score.
   3. Inside a live Chameleon `Camoufox` profile, verify zero IPv6, DNS, and WebRTC leaks.
3. **Test G3 — Next Serious Brand Gmail Creation A/B Check (Cost: $0, 15 minutes):**
   1. When ready for the next brand on a new dedicated US IP, open the Google signup page in a persistent Chameleon `Camoufox` profile.
   2. Stop before submitting if a QR wall appears, and log the exact prompt.
   3. Compare that result against opening signup on a clean intact stock phone (ideally on `router_ssid` Wi-Fi) with matching US timezone and language.
   4. Record whether mobile offers `"Skip"` while desktop forces QR MO-SMS.
4. **Test G4 — `ANDROID_ID` Foreground Check on Infinix X6815D (Cost: $0, 5 minutes):**
   1. Re-run Test T2's zero-account probe after a foreground `am switch-user 10` (not background `am start-user`).
   2. Check whether Infinix XOS truly shares `SSAID_USER_KEY` across Users `0` and `10`.

---

## 6. What We Could Not Find or Reach

1. **Direct raw thread scraping:** We stopped using local Python or curl fetches after a user permission denial. Therefore, search redirects hid numeric post IDs (`nodeseek.com/post-XXXXX-1` or `v2ex.com/t/XXXXXXX`) for several Chinese threads. To keep zero fabricated links, Section 7 lists only verbatim verified URLs or exact verified thread titles.
2. **Walled and poorly indexed Chinese forums (`Linux.do`, `HostLoc`):** `Linux.do` blocks search crawlers behind a login wall and returned zero direct indexed threads. `HostLoc` (`hostloc.com`) is poorly indexed; we reached it mainly through `hostloc.net` mirrors and cross-forum quotes.
3. **Censored underground SIM-bank and protocol markets:** `bbs.125.la` and `Baidu Tieba` returned zero indexed threads for `猫池`, `GoIP`, or bulk Gmail scripts due to `断卡行动` moderation. Public forums do not disclose private Telegram prices for leaked keyboxes, private RKP oracles, offshore SIM-bank leases, or the internal factory workflow behind 500-lot `过反重力普号 (~¥30)`.
4. **Unindexed Vietnamese and Indonesian forums:** Direct `site:` searches on `mmo4me.com`, `voz.vn`, `ads.id`, and `kaskus.co.id` returned zero thread hits. Vietnamese findings came from `r/vozforums`, `r/TroChuyenLinhTinh`, and English cross-checks.
5. **Audited quantitative farm telemetry:** Public forums report directional bans and per-SIM caps (`2–5`), not audited `N registered vs. N alive at Day 30` logs. They also lack hard lifetime per-phone signup counts before permanent Widevine burn and neutral 2026 Gmail survival rates for `GeeLark`/`DuoPlus`.
6. **Exact H2 2026 commit logs on `google-qr-sms-helper`:** Search snippets confirmed ongoing late-2026 usage and intermittent DOM breaks, but did not show exact `YYYY-MM-DD` commit histories to prove whether a late-Q4 2026 Google patch killed `[3,null,4]` permanently.

---

## 7. Source List

*(Excludes official Google docs, press reports, and SEO blogs. Lists exact verified URLs where surfaced verbatim; where search redirects hid numeric IDs, lists exact verified domain and verbatim thread title so zero URLs are guessed. Seller claims carry `[SELLER]`.)*

| Source / Exact Thread Title or Verified URL | Language | Verified Date | Evidence Level |
| :--- | :---: | :---: | :--- |
| `nodeseek.com` — `【避坑整理】关于近期Google“反向发短信”风控死局的原理梳理与账号安全加固建议` | ZH | `2026-12-07` | Repeated by many operators |
| `nodeseek.com` — `【避雷】曝光一个卖假的谷歌老号的` & `https://www.nodeseek.com/post-115709-1` (`mjj.728.hk`, `>=3` threads) | ZH | `2024-05` to `2026-12-02` | Repeated by many operators |
| `nodeseek.com` — `买成品号的佬们，注意检查下买来的邮箱是否设置了转发。。。差点被坑` & `被发了快100封邮件了` (`@gmailios.com`) | ZH | `2025-12-19`, `2026-02-01` | A few reports (multi-thread) |
| `nodeseek.com` — `「避雷」不要买肥鸡鸡账号feijiji.com` & `曝光个骗子发卡站` | ZH | `2025-05-07` | A few reports (multi-thread) |
| `nodeseek.com` — `DaisySMS 走了可惜了！` (+ 4 balance/migration threads on SMS-Activate & DaisySMS closures) | ZH | `2025-12` to `2026-03` | Repeated by many operators |
| `nodeseek.com` — `gmail过反重力普号可直登，反重力现在啥价格` (`[SELLER]` quotes + buyer discussion) | ZH | `2026` | Repeated (`[SELLER]` flagged) |
| `nodeseek.com` — IPIDEA / `922S5` / `ABC Proxy` takedown (`ClientHold`, lost balances) & `双ISP` replacement VPS threads (6+ threads) | ZH | `2026-01` to `2026-12` | Repeated by many operators |
| `nodeseek.com` — Overseas SIM (`Tello`, `ClubSIM` receive-only, `CMHK`, `CTM`, `Giffgaff` ban wave, `by.u`) & HK `送中` threads (15+ threads) | ZH | `2025–2026` | Repeated by many operators |
| `nodeseek.com` — `TextVerified` / `SMSPool` / `HeroSMS` (~20–30% pass) / `5sim` / `私卡` (`[SELLER]`) & `google-qr-sms-helper` test threads | ZH | `2026` | Repeated by many operators |
| `nodeseek.com` — `【分享】Gmail最新注册方法-向阿三致敬` (relative age `568d`) | ZH | `~2025-05` *(possibly out of date)* | One person's story |
| `nodeseek.com` — `把批量注册谷歌(网页版)的方法公开了` (relative age `428d`) | ZH | `~2025-10` *(possibly out of date)* | One person's story + replies |
| `nodeseek.com` — `求助：有没有什么低价的谷歌Gmail邮箱渠道` (`点击农场` runoff) | ZH | `2025–2026` *(exact month unverified)* | One person's story |
| `v2ex.com` — `Google 账户风控新政策，需要原手机号发短信！发短信！` | ZH | `2025-07` / `2025-08` | Repeated by many operators |
| `v2ex.com` — `现在在国内还有办法注册Google 账号吗？` (`96831`, `85264522353`, `Giffgaff`, mobile apps) | ZH | `2026-06` to `2026-10` | Repeated by many operators |
| `https://www.v2ex.com/t/966503` (Pixel, Android Multi-User / Work Profile, `GSF`, `ANDROID_ID` isolation) | ZH | `2023–2024` *(possibly out of date)* | Technical practitioner thread |
| `v2ex.com` — iOS Gmail App skip-phone, `老号带新号`, Sept–Oct 2025 Play Integrity keybox revocations, IPIDEA outages, Bright Data KYC, Family Group chain bans, and appeals (25+ threads) | ZH | `2024–2026` | Repeated by many operators |
| `bbs.kanxue.com` — `[原创]不用提取CDI_Leaf：把KeyMint TA 变成RKP 签名Oracle，实战拿到Google 签发的attestation keybox` | ZH | `2026-10-16` | Technical writeup (1 author) |
| `bbs.kanxue.com` — `[原创]利用Fenrir漏洞提取真机keybox rkp实战经验` | ZH | `2026-10-17` | Technical writeup (1 author) |
| `bbs.kanxue.com` — `[原创]Google Integrity 校验始末与中间人攻击` | ZH | `2026-06-10` | Technical writeup (1 author) |
| `bbs.kanxue.com` — 4 earlier Play Integrity / `DroidGuard` / `PairIP` / `android.gpia` reverse-engineering threads | ZH | `2025-08-11` to `2025-10-15` *(possibly out of date)* | Repeated technical reports |
| `52pojie.cn` & `bbs.kanxue.com` — `AutoX.js` / `EasyClick` / `懒人精灵` / `冰狐` / `AccessibilityManager` / `UiAutomation` / `uinput` / OTG HID (`CH9329`) & sensor telemetry threads | ZH | `2024–2026` | Repeated by technical practitioners |
| `hostloc.net` & `nodeloc.com` — Bulk `毛坯号` (`只保首登`), `MajorPhones`, `HeroSMS`, and alias tooling threads | ZH | `2024–2026` | A few reports |
| `wearesellers.com` & `cifnews.com` — Google Ads/GMC `规避系统` warming, `GP号` (`独享家宽` + `DUNS` + `12+14`), and static ISP vs. S5 threads | ZH | `2025–2026` | Repeated by cross-border operators |
| `dcard.tw`, `ptt.cc`, `lihkg.com`, `zhihu.com`, `smzdm.com` — Post-ban auto-billing / English live chat, PhotoDNA bans, Huaqiangbei `主板机` teardowns & `割韭菜` warnings | ZH | `2024–2026` | Repeated (mixed quality on Zhihu) |
| `https://github.com/havenicec/google-qr-sms-helper`, `https://github.com/Dgkncn/google-qr-sms-auto-helper`, `https://github.com/giauphan/google-qr-sms` | ZH / EN | `2026` | Direct open-source artifacts |
| `github.com` & `gitee.com` — `TrickyStoreOSS`, `keybox-warden`, `botguard-reverse`, `microg/GmsCore`, `Aircontroller-scrcpy`, LINUX DO takeover SOP | ZH / EN | `2025–2026` | Direct open-source artifacts |
| `zenno.club/discussion/threads` — `Нужен совет по массовому регу Google (Gmail). Упёрся в SMS-верификацию и фрод` (+ ZennoDroid USB/Huananzhi/LM2596S/5–10d `отлежка` threads) | RU | `2024–2026` | Repeated by many operators |
| `lolz.live`, `searchengines.guru`, `habr.com` — GoIP inbound OTP vs. QR walls, SMS-PVA burn, battery-less phone racks | RU | `2024–2026` | Repeated (`[SELLER]` flagged on Lolz) |
| `reddit.com` (`r/vozforums`, `r/TroChuyenLinhTinh`) — Vietnamese Box Phone Farm hardware failures & `lùa gà` backlash | VI | `2024–2026` | Repeated by independent operators |
| `https://www.blackhatworld.com/seo/daisysms-will-be-shutting-down-on-march-26.1796462/` (+ Mar 2026 replacement & Oct–Nov 2026 Gmail QR-SMS / IPIDEA threads) | EN | `2025-09` to `2026-11` | Repeated (`[SELLER]` flagged on marketplace) |
| `reddit.com` (`r/GMail`, `r/degoogle`, `r/PartneredYoutube`, `r/NewTubers`, `r/coldemail`, `r/Magisk`, `r/webscraping`, `r/ProxyUseCases`) & `https://www.reddit.com/r/Android/comments/15s9345/google_removed_island_and_shelter_apps_from_the_play_store/` | EN | `2024–2026` | Repeated by many operators |
| `discuss.ai.google.dev` — Indonesian local carrier (`Telkomsel`/`by.u`/`Indosat`/`XL`) `Not Delivered` failures on US short codes `244444`/`96831` | EN / ID | `2025–2026` | Repeated by affected users |
| `news.ycombinator.com` — Reverse-SMS QR cost-shifting & short-code carrier failure analysis | EN | `2025–2026` | A few reports |
| `tinhte.vn`, VN box vendors, `hero-sms.com`, `juejin.cn`, `r/ProxySellerOfficial` | VI / ZH / EN | `2024–2026` | **`[SELLER]` only** (never used alone as evidence) |
