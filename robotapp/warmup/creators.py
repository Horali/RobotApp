"""Per-brand creator lists for niche detection and seed-and-steer search (warmup fix S2, 2026-12-13).

Built by hand (read only) from ClipMaker ``presets/streamers/*.json`` (login + display name) and the
``warmup.db`` ``personas`` table (niche keywords + search queries), because the live brands' personas
(jordan, kai, hoops_debate_guy, marcus_2) are in the database, not in ``presets/warmup/personas.json``.
RobotApp never reads ClipMaker files at run time.

Public API for S3 (search, seed and steer):
- ``is_niche(text, brand, extra_keywords=None) -> bool``
- ``niche_terms(brand, extra_keywords=None) -> set[str]``
- ``seed_creators(brand)``: ranked seed searches with a name, handle, and role.
- ``platform_seed_allowlist(brand, platform)``: platform-specific identities by normalized handle.

The niche classifier uses the generic creator list and brand keywords. The platform lists supply
verified search targets. A creator handle that contains the main handle (for example
``ishowspeedclips``) also counts as a fan page.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from . import brand_files
from .plan import (
    GAMING_WORDS,
    OFF_LIMITS_BRANDS,
    _INVISIBLE_RE,
    niche_match,
    norm_handle,
    normalize_niche_text,
    split_camel_text,
)

# Legacy fallback kept for one release (presets/brands/<brand_id>.json is the primary source).
_LEGACY_BRANDS: dict[str, dict[str, Any]] = {
    "a271b3cb": {
        "names": ("speed expedia clips", "ishowspeed", "speed"),
        "main": {"name": "IShowSpeed", "handle": "ishowspeed"},
        "fan_pages": [],
        "related": [
            {"name": "Kai Cenat", "handle": "kaicenat"},
            {"name": "Adin Ross", "handle": "adinross"},
        ],
        "keywords": ("ishowspeed", "ishow speed", "speed", "expedia", "speed stream"),
        "gaming": True,
    },
    "42637bcb": {
        "names": ("timmy clips", "skiimasktimmy", "timmy"),
        "main": {"name": "SkiiMaskTimmy", "handle": "skiimasktimmy"},
        "fan_pages": [],
        "related": [{"name": "Jynxzi", "handle": "jynxzi"}],
        "keywords": ("skiimasktimmy", "skiimask timmy", "timmy", "extraction shooter", "pistol only"),
        "gaming": True,
    },
    "f3a1aa5a": {
        "names": ("g2gchannel clips", "g2gchannel", "g2g"),
        "main": {"name": "G2G Channel", "handle": "theg2gchannel"},
        "fan_pages": [],
        "related": [{"name": "Grind to Glory", "handle": ""}],
        "keywords": (
            "g2g", "g2g channel", "theg2gchannel", "grind to glory", "nba", "nfl", "college football", "boxing",
            "sports debate", "watch party", "hot takes",
        ),
        "gaming": False,
    },
    "a3fbbea9": {
        "names": ("vtubers clips", "vtubers"),
        "main": {"name": "vtubers", "handle": ""},
        "fan_pages": [
            {"name": "Momenzu", "handle": "momenzuvt"},
            {"name": "PebbleSonaa", "handle": "pebblesonaa"},
            {"name": "SimpostingCh", "handle": "simpostingch"},
            {"name": "Takopon Clips", "handle": "takoponclips"},
            {"name": "Kowkarot", "handle": "Kowkarot"},
            {"name": "Sushi Clips", "handle": "SushiHololiveClips"},
            {"name": "Vtube Tengoku", "handle": "VTengoku"},
            {"name": "Ahoy VTuber", "handle": "AhoyVTuber"},
            {"name": "Sashimi Clips", "handle": "SashimiClips"},
        ],
        "related": [
            {"name": "hololive", "handle": ""},
            {"name": "NIJISANJI", "handle": ""},
        ],
        "keywords": (
            # Original baseline terms
            "vtuber", "vtubers", "hololive", "nijisanji", "vtuber debut", "vtuber clips",
            # EN/ID/JP unambiguous VTuber terms (never bare '切り抜き')
            "vtubing", "envtuber", "jpvtuber", "idvtuber",
            "holostars", "holomem", "holomems", "holomyth", "holoadvent", "holojustice",
            "holopromise", "holocouncil", "holocure", "hologra", "holofes", "holoexpo",
            "holox", "holoro", "holoen", "holojp", "holoid", "holotori",
            "hololive production", "hololive english", "hololive indonesia",
            "hololive gamers", "hololive dev_is", "hololive regloss", "hololive flow glow",
            "nijien", "nijijp", "vshojo", "phase connect", "phaseconnect", "vspo", "neoporte",
            "kronies",
            "ホロライブ", "ホロスタ", "ホロスターズ", "ホロメン", "ホロぐら", "ホロライブ切り抜き",
            "にじさんじ", "にじさんじ切り抜き", "ぶいすぽ", "ぶいすぽっ", "ぶいすぽ切り抜き",
            "ネオポルテ", "ブイチューバー", "バーチャルyoutuber", "vチューバー",
            "vtuber切り抜き", "vチューバー切り抜き", "ホロ切り抜き",
            # Hololive JP Gen 0-6 & Gamers (full names EN/JP + unambiguous nicknames)
            "tokino sora", "ときのそら", "robocosan", "ロボ子さん",
            "sakura miko", "さくらみこ", "hoshimachi suisei", "星街すいせい", "azki",
            "aki rosenthal", "アキ・ローゼンタール", "akai haato", "赤井はあと", "haachama", "はあちゃま",
            "shirakami fubuki", "白上フブキ", "natsuiro matsuri", "夏色まつり",
            "nakiri ayame", "百鬼あやめ", "yuzuki choco", "癒月ちょこ", "oozora subaru", "大空スバル",
            "ookami mio", "大神ミオ", "nekomata okayu", "okayu nekomata", "猫又おかゆ",
            "inugami korone", "korone inugami", "戌神ころね",
            "usada pekora", "兎田ぺこら", "pekora",
            "shiranui flare", "不知火フレア", "shirogane noel", "白銀ノエル",
            "houshou marine", "宝鐘マリン",
            "tsunomaki watame", "角巻わため", "tokoyami towa", "常闇トワ", "himemori luna", "姫森ルーナ",
            "kiryu coco", "桐生ココ", "amane kanata", "天音かなた",
            "yukihana lamy", "雪花ラミィ", "momosuzu nene", "桃鈴ねね",
            "shishiro botan", "獅白ぼたん", "omaru polka", "尾丸ポルカ",
            "laplus darknesss", "la+ darknesss", "ラプラス・ダークネス",
            "takane lui", "鷹嶺ルイ", "hakui koyori", "博衣こより",
            "sakamata chloe", "沙花叉クロヱ", "kazama iroha", "風真いろは",
            "murasaki shion", "紫咲シオン", "minato aqua", "湊あくあ",
            # Hololive DEV_IS (ReGLOSS, FLOW GLOW, ASOBI☆MAWARI-TAI!)
            "otonose kanade", "音乃瀬奏", "音乃濑奏",
            "ichijou ririka", "一条莉々華", "juufuutei raden", "儒烏風亭らでん", "todoroki hajime", "轟はじめ",
            "isaki riona", "響咲リオナ", "koganei niko", "虎金妃笑虎",
            "mizumiya su", "水宮枢", "rindo chihaya", "輪堂千速", "kikirara vivi", "綺々羅々ヴィヴィ",
            "suzuna tsuzuri", "鈴鳴つづり", "hyakuto kyoko", "百灯キョーコ",
            "achichi mela", "熱千めら", "sorashina sopia", "宙科そぴあ",
            # Hololive ID
            "ayunda risu", "アユンダ・リス", "moona hoshinova", "ムーナ・ホシノヴァ",
            "airani iofifteen", "アイラニ・イオフィフティーン",
            "kureiji ollie", "クレイジー・オリー", "anya melfissa", "アーニャ・メルフィッサ",
            "pavolia reine", "パヴォリア・レイネ",
            "vestia zeta", "ベスティア・ゼータ", "kaela kovalskia", "カエラ・コヴァルスキア",
            "kobo kanaeru", "こぼ・かなえる",
            # Hololive EN (Myth, Council/Promise, Advent, Justice)
            "mori calliope", "森カリオペ", "takanashi kiara", "小鳥遊キアラ",
            "ninomae ina'nis", "ninomae inanis", "一伊那尓栖",
            "gawr gura", "がうる・ぐら", "watson amelia", "ワトソン・アメリア",
            "ouro kronii", "オーロ・クロニー", "kronii",
            "hakos baelz", "ハコス・ベールズ", "baelz",
            "nanashi mumei", "七詩ムメイ", "ceres fauna", "セレス・ファウナ",
            "shiori novella", "シオリ・ノヴェラ",
            "koseki bijou", "古石ビジュー", "biboo",
            "nerissa ravencroft", "ネリッサ・レイヴンクロフト",
            "fuwawa abyssgard", "フワワ・アビスガード",
            "mococo abyssgard", "モココ・アビスガード",
            "fuwamoco", "fuwawa", "mococo",
            "elizabeth rose bloodflame", "エリザベス・ローズ・ブラッドフレイム",
            "gigi murin", "ジジ・ムリン", "cecilia immergreen", "セシリア・イマーグリーン",
            "raora panthera", "ラオーラ・パンテーラ", "raora",
            # Nijisanji, major indie VTubers, duos, and unique official handles
            "chibidoki", "ironmouse", "dokibird", "zentreya", "filian", "shylily", "bipsquamp",
            "neuro-sama", "neurosama", "henya the genius", "kson", "mikeneko",
            "vox akuma", "luca kaneshiro", "ike eveland", "shu yamino", "mysta rias",
            "elira pendora", "pomu rainpuff", "finana ryugu", "selen tatsuki", "scarle yonaguni",
            "pekomiko", "okakoro", "takamori", "baerys", "kronmei", "autofister",
            "oll13k", "fbkfoxhololive", "lizrose_holoen",
        ),
        "compound_roots": (
            "vtuber", "vtubing", "hololive", "nijisanji", "holostars", "vshojo",
            "phaseconnect", "holocure", "fuwamoco", "fuwawa", "mococo", "pekora",
            "kronii", "biboo", "chibidoki", "ironmouse", "dokibird", "zentreya",
            "shylily", "haachama", "mikeneko", "bipsquamp",
            "kosekibijou", "moricalliope", "gawrgura", "ourokronii", "hakosbaelz",
            "takanashikiara", "ninomaeinanis", "shiorinovella", "nerissaravencroft",
            "elizabethrosebloodflame", "erbloodflame", "gigimurin", "ceciliaimmergreen", "raorapanthera",
            "kobokanaeru", "kureijiollie", "vestiazeta", "kaelakovalskia", "moonahoshinova",
            "ayundarisu", "airaniiofifteen", "pavoliareine", "anyamelfissa",
            "hoshimachisuisei", "usadapekora", "houshoumarine", "sakuramiko",
            "shirakamifubuki", "nekomataokayu", "inugamikorone", "sakamatachloe",
            "robocosan", "momosuzunene", "oozorasubaru", "hakuikoyori", "takanelui",
            "kazamairoha", "yukihanalamy", "shishirobotan", "omarupolka",
            "tsunomakiwatame", "tokoyamitowa", "himemoriluna", "nakiriayame",
            "ookamimio", "tokinosora", "suzunatsuzuri", "rindochihaya", "otonosekanade",
            "juufuuteiraden", "kikiraravivi", "isakiriona", "koganeiniko", "mizumiyasu",
            "ichijouririka", "todorokihajime", "momenzuvt", "pebblesonaa", "simpostingch",
            "hiodoshiao", "tsukumosana", "samekosaba", "niminightmare", "dooby3d",
            "mintfantome", "v4mirai", "pipkinpippa", "rinpenrose",
            "shigureui", "kizunaai", "vedal987", "holoflowglow", "holodevis", "irysholoen",
        ),
        "fan_handle_patterns": (
            r"(?<![a-z0-9])holo(?:clips?|shorts?|shortclips?|fans?|live|stars?|mems?|memes?|cure|fes|expo|myth|advent|justice|promise|council|gamers|regloss|flowglow|devis|earth|tori|daily|moments?|news|edits?|subs?|highlights?)[a-z0-9]*",
            r"(?<![a-z0-9])holocuts?(?![a-z])",
            r"(?<![a-z0-9])hologra(?![a-z])",
            r"holo(?:en|jp|id|pro|prod|x|ch|tl)(?:clips?|fans?|official|vt)?[0-9]*$",
            r"(?<![a-z0-9])niji(?:clips?|shorts?|fans?|sanji|live|daily|moments?|news|edits?|subs?|highlights?)[a-z0-9]*",
            r"(?<![a-z0-9])nijicuts?(?![a-z])",
            r"niji(?:en|jp|id|tl)(?:clips?|fans?|official|vt)?[0-9]*$",
        ),
        "cooccur_groups": (
            ("ina", "kiara", "calli", "calliope", "gura", "irys", "kronii", "baelz", "mumei", "fauna", "shiori", "biboo", "bijou", "nerissa", "fuwawa", "mococo", "raora", "gigi", "murin", "cecilia", "bloodflame"),
            ("risu", "moona", "iofi", "ollie", "zeta", "kaela", "kobo"),
            ("pekora", "miko", "suisei", "fubuki", "mio", "okayu", "korone", "watame", "towa", "lamy", "botan", "polka", "laplus", "koyori", "iroha", "ayame", "haachama", "raden", "chihaya", "tsuzuri", "roboco", "shion", "kanata", "nene", "kanade", "ririka", "hajime", "riona"),
        ),
        "gaming": False,
        "platform_seeds": {
            "tiktok": [
                {
                    "name": "hololive", "handle": "suisei_hosimati_hololive", "role": "related",
                    "alternate_handles": (
                        "hololive_official", "hololive_en", "hololiveid_official",
                        "houshoumarine_hololivejp", "nekomataokayu_hololive", "fbkfoxhololive",
                        "sakamatachloe_hololive", "azki_hololive",
                    ),
                },
                {"name": "hololive", "handle": "hololive_official", "role": "related"},
                {"name": "hololive English", "handle": "hololive_en"},
                {"name": "hololive Indonesia", "handle": "hololiveid_official"},
                {"name": "Houshou Marine", "handle": "houshoumarine_hololivejp"},
                {"name": "Nekomata Okayu", "handle": "nekomataokayu_hololive"},
                {"name": "Shirakami Fubuki", "handle": "fbkfoxhololive"},
                {"name": "Sakamata Chloe", "handle": "sakamatachloe_hololive"},
                {"name": "AZKi", "handle": "azki_hololive"},
                {"name": "Kobo Kanaeru", "handle": "kobokanaeru"},
                {"name": "Kureiji Ollie", "handle": "oll13k"},
                {"name": "Vestia Zeta", "handle": "vestiazeta"},
                {"name": "Kaela Kovalskia", "handle": "kaelakovalskia"},
                {"name": "Moona Hoshinova", "handle": "moonahoshinova_holoid"},
                {"name": "Ayunda Risu", "handle": "ayundarisuch"},
                {"name": "Pavolia Reine", "handle": "pavoliareine_holoid"},
                {"name": "Mori Calliope", "handle": "moricalliope"},
                {"name": "Gawr Gura", "handle": "gawrgura"},
                {"name": "Koseki Bijou", "handle": "kosekibijou"},
                {"name": "Ouro Kronii", "handle": "ourokronii_holoen"},
                {"name": "Hakos Baelz", "handle": "hakosbaelz_holoen"},
                {"name": "NIJISANJI", "handle": "nijisanji_official"},
            ],
            "youtube": [
                {
                    "name": "hololive", "handle": "hololive", "role": "related",
                    "verified_title": "hololive ホロライブ - VTuber Group",
                    "alternate_handles": ("hololiveEnglish", "hololiveIndonesia"),
                    "legacy_alternate_handles": ("hololiveEnglish",),
                },
                {
                    "name": "hololive English", "handle": "hololiveEnglish",
                    "verified_title": "hololive English",
                },
                {
                    "name": "hololive Indonesia", "handle": "hololiveIndonesia",
                    "verified_title": "hololive Indonesia",
                },
                {
                    "name": "Mori Calliope", "handle": "MoriCalliope",
                    "verified_title": "Mori Calliope Ch. hololive-EN",
                },
                {
                    "name": "Koseki Bijou", "handle": "KosekiBijou",
                    "verified_title": "Koseki Bijou Ch. hololive-EN",
                },
                {
                    "name": "FUWAMOCO", "handle": "FUWAMOCOch",
                    "verified_title": "FUWAMOCO Ch. hololive-EN",
                },
                {
                    "name": "Nerissa Ravencroft", "handle": "NerissaRavencroft",
                    "verified_title": "Nerissa Ravencroft Ch. hololive-EN",
                },
                {
                    "name": "Ouro Kronii", "handle": "OuroKronii",
                    "verified_title": "Ouro Kronii Ch. hololive-EN",
                },
                {
                    "name": "Hakos Baelz", "handle": "HakosBaelz",
                    "verified_title": "Hakos Baelz Ch. hololive-EN",
                },
                {
                    "name": "Takanashi Kiara", "handle": "TakanashiKiara",
                    "verified_title": "Takanashi Kiara Ch. hololive-EN",
                },
                {
                    "name": "Gawr Gura", "handle": "gawrgura",
                    "verified_title": "Gawr Gura Ch. hololive-EN",
                },
                {
                    "name": "IRyS", "handle": "IRyS",
                    "verified_title": "IRyS Ch. hololive-EN",
                },
                {
                    "name": "Ninomae Ina'nis", "handle": "NinomaeInanis",
                    "verified_title": "Ninomae Ina'nis Ch. hololive-EN",
                },
                {
                    "name": "Shiori Novella", "handle": "ShioriNovella",
                    "verified_title": "Shiori Novella Ch. hololive-EN",
                },
                {
                    "name": "Elizabeth Rose Bloodflame", "handle": "ElizabethRoseBloodflame",
                    "verified_title": "Elizabeth Rose Bloodflame Ch. hololive-EN",
                },
                {
                    "name": "Gigi Murin", "handle": "GigiMurin",
                    "verified_title": "Gigi Murin Ch. hololive-EN",
                },
                {
                    "name": "Raora Panthera", "handle": "RaoraPanthera",
                    "verified_title": "Raora Panthera Ch. hololive-EN",
                },
                {
                    "name": "Kobo Kanaeru", "handle": "KoboKanaeru",
                    "verified_title": "Kobo Kanaeru Ch. hololive-ID",
                },
                {
                    "name": "Kureiji Ollie", "handle": "KureijiOllie",
                    "verified_title": "Kureiji Ollie Ch. hololive-ID",
                },
                {
                    "name": "Vestia Zeta", "handle": "VestiaZeta",
                    "verified_title": "Vestia Zeta Ch. hololive-ID",
                },
                {
                    "name": "Kaela Kovalskia", "handle": "KaelaKovalskia",
                    "verified_title": "Kaela Kovalskia Ch. hololive-ID",
                },
                {
                    "name": "Moona Hoshinova", "handle": "MoonaHoshinova",
                    "verified_title": "Moona Hoshinova hololive-ID",
                },
                {
                    "name": "Ayunda Risu", "handle": "ayunda_risu",
                    "verified_title": "Ayunda Risu Ch. hololive-ID",
                },
                {
                    "name": "Hoshimachi Suisei", "handle": "HoshimachiSuisei",
                    "verified_title": "Suisei Channel",
                },
                {
                    "name": "Usada Pekora", "handle": "UsadaPekora",
                    "verified_title": "Pekora Ch. 兎田ぺこら",
                },
                {
                    "name": "Houshou Marine", "handle": "HoushouMarine",
                    "verified_title": "Marine Ch. 宝鐘マリン",
                },
                {
                    "name": "Sakura Miko", "handle": "SakuraMiko",
                    "verified_title": "Miko Ch. さくらみこ",
                },
                {
                    "name": "Shirakami Fubuki", "handle": "ShirakamiFubuki",
                    "verified_title": "フブキCh。白上フブキ",
                },
                {
                    "name": "Takopon Clips", "handle": "takoponclips", "role": "fan_page",
                    "verified_title": "Takopon Clips",
                },
                {
                    "name": "Kowkarot", "handle": "Kowkarot", "role": "fan_page",
                    "verified_title": "Kowkarot",
                },
                {
                    "name": "Sushi Clips", "handle": "SushiHololiveClips", "role": "fan_page",
                    "verified_title": "Sushi Clips",
                },
                {
                    "name": "Vtube Tengoku", "handle": "VTengoku", "role": "fan_page",
                    "verified_title": "Vtube Tengoku",
                },
                {
                    "name": "Ahoy VTuber", "handle": "AhoyVTuber", "role": "fan_page",
                    "verified_title": "Ahoy VTuber Ch.",
                },
                {
                    "name": "Sashimi Clips", "handle": "SashimiClips", "role": "fan_page",
                    "verified_title": "Sashimi Clips",
                },
            ],
            "instagram": [
                {
                    "name": "hololive", "handle": "hololiveproduction_en", "role": "related",
                    "alternate_handles": (
                        "hololiveid_official", "kureijiollie", "robocosan_hololive",
                        "momosuzunene_hololive", "ayunda_risu", "airani_iofifteen",
                        "hololiverecords", "hololive_official",
                    ),
                },
                {"name": "Kureiji Ollie", "handle": "kureijiollie"},
                {"name": "Kobo Kanaeru", "handle": "kobokanaeru"},
                {"name": "Moona Hoshinova", "handle": "moonahoshinova"},
                {"name": "Vestia Zeta", "handle": "vestiazeta"},
                {"name": "Kaela Kovalskia", "handle": "kaelakovalskia"},
                {"name": "Ayunda Risu", "handle": "ayunda_risu"},
                {"name": "Airani Iofifteen", "handle": "airani_iofifteen"},
                {"name": "Pavolia Reine", "handle": "pavoliareine"},
                {"name": "Anya Melfissa", "handle": "anyamelfissa"},
                {"name": "Mori Calliope", "handle": "moricalliope_official"},
                {"name": "Elizabeth Rose Bloodflame", "handle": "lizrose_holoen"},
                {"name": "Nerissa Ravencroft", "handle": "nerissa_ravencroft"},
                {"name": "Raora Panthera", "handle": "raorapanthera_hololiveen"},
                {"name": "Robocosan", "handle": "robocosan_hololive"},
                {"name": "Momosuzu Nene", "handle": "momosuzunene_hololive"},
                {"name": "Hoshimachi Suisei", "handle": "hoshimachisuisei_official"},
                {"name": "Oozora Subaru", "handle": "oozorasubaru"},
                {"name": "hololive Indonesia", "handle": "hololiveid_official"},
                {"name": "hololive Records", "handle": "hololiverecords"},
                {"name": "NIJISANJI EN", "handle": "nijisanji_en"},
            ],
        },
    },
}

_FAN_TOKEN_MIN = 6
_OCR_FUZZY_ROOT_MIN = 5
_OCR_AUTO_ROOT_MIN = 8
_OCR_CONFUSABLE_ROOTS: tuple[str, ...] = (
    "hololive", "vtuber", "vtubers", "nijisanji", "biboo", "pekora", "kronii",
    "fuwawa", "mococo", "fuwamoco", "baelz", "raora", "chibidoki", "ironmouse",
    "dokibird", "robocosan", "bipsquamp",
)
_CAMEL_SPLIT_ALLOWED_SHORT: frozenset[str] = frozenset({"biboo", "raora", "baelz", "pekora", "kronii", "fuwawa", "mococo"})

# Active merged brand map: presets/brands/*.json take precedence over _LEGACY_BRANDS.
# Mutated in-place when files change so cached references like BRANDS.get("a3fbbea9") stay stable.
BRANDS: dict[str, dict[str, Any]] = {}


def _refresh_brands() -> dict[str, dict[str, Any]]:
    """Sync ``BRANDS`` in place from ``presets/brands/*.json`` with ``_LEGACY_BRANDS`` fallback."""
    file_entries = brand_files.load_creator_entries()
    merged: dict[str, dict[str, Any]] = dict(_LEGACY_BRANDS)
    merged.update(file_entries)
    for stale in list(BRANDS.keys()):
        if stale not in merged:
            BRANDS.pop(stale, None)
    for key, entry in merged.items():
        if key not in BRANDS or BRANDS[key] != entry:
            BRANDS[key] = entry
    return BRANDS


_refresh_brands()


def brand_source(brand: str) -> str:
    """Return ``'file'``, ``'legacy'``, or ``'none'`` indicating where ``brand`` resolves."""
    raw = (brand or "").strip().lower()
    if not raw or brand_files.is_off_limits_ref(raw):
        return "none"
    if brand_files.find_brand(raw) is not None:
        return "file"
    if raw in _LEGACY_BRANDS:
        return "legacy"
    if re.fullmatch(r"[0-9a-f]{32}", raw) and raw[:8] in _LEGACY_BRANDS:
        return "legacy"
    for entry in _LEGACY_BRANDS.values():
        if raw in entry["names"]:
            return "legacy"
    return "none"


def _auto_compound_roots(entry: dict[str, Any]) -> list[str]:
    """Combine explicit ``compound_roots`` with glued ASCII multi-word keywords (len >= 8) for opt-in brands."""
    explicit = [str(r).lower() for r in (entry.get("compound_roots") or ()) if str(r)]
    if not explicit:
        return []
    roots = list(explicit)
    seen = set(roots)
    for kw in entry.get("keywords") or ():
        s = str(kw or "").strip().lower()
        if " " not in s:
            continue
        glued = re.sub(r"[^a-z0-9]", "", s)
        if len(glued) >= _OCR_AUTO_ROOT_MIN and glued.isascii() and glued not in seen:
            seen.add(glued)
            roots.append(glued)
    return roots


def _levenshtein_le_one(a: str, b: str) -> bool:
    """True when strings ``a`` and ``b`` are within Levenshtein edit distance <= 1."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        diffs = 0
        for ca, cb in zip(a, b):
            if ca != cb:
                diffs += 1
                if diffs > 1:
                    return False
        return True
    short, long = (a, b) if la < lb else (b, a)
    i = j = diffs = 0
    while i < len(short) and j < len(long):
        if short[i] == long[j]:
            i += 1
            j += 1
        else:
            diffs += 1
            if diffs > 1:
                return False
            j += 1
    return True


_OCR_THIN_DROP_CHARS = frozenset({"l", "i", "t", "r"})


def _ocr_thin_char_drop(glued: str, root: str) -> bool:
    """True only when ``glued`` equals ``root`` minus one dropped thin OCR glyph (l/i/t/r).

    Avoids arbitrary 1-char substitutions (e.g. sololive/halolive -> hololive, ironhouse -> ironmouse).
    """
    if len(glued) != len(root) - 1:
        return False
    i = j = 0
    dropped = ""
    while i < len(glued) and j < len(root):
        if glued[i] == root[j]:
            i += 1
            j += 1
        elif not dropped:
            dropped = root[j]
            j += 1
        else:
            return False
    if not dropped:
        dropped = root[-1]
    return dropped in _OCR_THIN_DROP_CHARS


def _ocr_skeleton(token: str) -> str:
    """Collapse sans-serif OCR lookalikes (I/l/1/| -> i, 0 -> o, $ -> s) for >=8-char root checks."""
    return (
        token.replace("0", "o")
        .replace("|", "i")
        .replace("1", "i")
        .replace("l", "i")
        .replace("$", "s")
    )


def _ocr_fuzzy_hit(ocr_text: str, entry: dict[str, Any]) -> str:
    """Match unambiguous niche roots inside OCR text tolerant of common OCR confusions and 1-char drops."""
    cleaned = _INVISIBLE_RE.sub("", unicodedata.normalize("NFKC", ocr_text or ""))
    if not cleaned:
        return ""
    explicit_ocr = entry.get("ocr_confusable_roots")
    if explicit_ocr:
        roots = [str(r).lower() for r in explicit_ocr if len(str(r)) >= _OCR_FUZZY_ROOT_MIN]
    elif entry.get("compound_roots") is None and "vtuber" not in (entry.get("keywords") or ()):
        roots = []
    else:
        roots = [r for r in _OCR_CONFUSABLE_ROOTS if len(r) >= _OCR_FUZZY_ROOT_MIN]
    auto_roots = [r for r in _auto_compound_roots(entry) if len(r) >= _OCR_AUTO_ROOT_MIN]
    check_roots = list(dict.fromkeys([*roots, *auto_roots]))
    if not check_roots:
        return ""
    long_roots = [r for r in check_roots if len(r) >= _OCR_AUTO_ROOT_MIN]
    long_skeletons = [(r, _ocr_skeleton(r)) for r in long_roots]

    raw_words = re.findall(r"[a-z0-9|$_.]+", f"{cleaned} {split_camel_text(cleaned)}".lower())
    for raw in raw_words:
        glued = raw.replace("_", "").replace(".", "")
        if len(glued) < _OCR_FUZZY_ROOT_MIN:
            continue
        # 1. Digit/symbol glyph confusions (0/o, 1/i/l, |/l, $/s) on >=5-char unambiguous roots.
        if any(ch in glued for ch in ("0", "1", "|", "$")):
            variants = {
                glued.replace("0", "o").replace("|", "l").replace("$", "s").replace("1", "i"),
                glued.replace("0", "o").replace("|", "l").replace("$", "s").replace("1", "l"),
            }
            for variant in variants:
                for root in check_roots:
                    if root == variant or (len(root) >= 6 and root in variant):
                        return f"fuzzy:{root}"
        if len(glued) < _OCR_AUTO_ROOT_MIN - 1:
            continue
        # 2. Sans-serif I/l/1/| skeleton matching (e.g. @lsakiRiona -> isakiriona) strictly on >=8-char roots.
        skel = _ocr_skeleton(glued)
        for root, rskel in long_skeletons:
            if skel == rskel or (len(root) >= 9 and rskel in skel):
                return f"fuzzy:{root}"
        # 3. Classic OCR ligature expansions (d -> ol/lo, rn -> m, vv -> w) on >=8-char roots (e.g. @hdoliveEnglish).
        if "d" in glued or "rn" in glued or "vv" in glued:
            lig_variants: set[str] = set()
            if "d" in glued:
                lig_variants.add(glued.replace("d", "ol", 1))
                lig_variants.add(glued.replace("d", "lo", 1))
            if "rn" in glued:
                lig_variants.add(glued.replace("rn", "m"))
            if "vv" in glued:
                lig_variants.add(glued.replace("vv", "w"))
            for lv in lig_variants:
                lv_skel = _ocr_skeleton(lv)
                for root, rskel in long_skeletons:
                    if lv == root or lv_skel == rskel:
                        return f"fuzzy:{root}"
        # 4. Single dropped thin OCR glyph (e.g. #holoive -> hololive) strictly on >=8-char roots.
        for root in long_roots:
            if _ocr_thin_char_drop(glued, root):
                return f"fuzzy:{root}"
    return ""


_OFF_LIMITS_BRAND_TOKENS: tuple[str, ...] = (
    "gta6",
    "gta 6",
    "gta6clips",
    "gta 6 clips",
    "grand theft auto",
)


def _is_off_limits_brand(brand: str) -> bool:
    """True when ``brand`` matches an off-limits brand id, 8-hex key, or GTA 6 Clips identifier."""
    raw = (brand or "").strip().lower()
    if not raw:
        return False
    if raw in OFF_LIMITS_BRANDS or any(raw == b[:8] or raw.startswith(b[:8]) for b in OFF_LIMITS_BRANDS):
        return True
    spaced = " ".join(re.sub(r"[^a-z0-9]+", " ", raw).split())
    glued = spaced.replace(" ", "")
    return any(
        tok in raw or tok in spaced or tok.replace(" ", "") in glued
        for tok in _OFF_LIMITS_BRAND_TOKENS
    )


def _brand_entry(brand: str) -> dict[str, Any] | None:
    """Find a brand by full id, 8-hex key, or a known name (case-insensitive). Off-limits brands -> None."""
    raw = (brand or "").strip().lower()
    if not raw or _is_off_limits_brand(raw):
        return None
    brands = _refresh_brands()
    if raw in brands:
        return brands[raw]
    if re.fullmatch(r"[0-9a-f]{32}", raw) and raw[:8] in brands:
        return brands[raw[:8]]
    for entry in brands.values():
        if raw in entry["names"]:
            return entry
    return None


def known_brand(brand: str) -> bool:
    return _brand_entry(brand) is not None


def niche_terms(brand: str, extra_keywords: set[str] | list[str] | None = None) -> set[str]:
    """Words and phrases that mark a clip as niche for ``brand``.

    Known brand: its creators + keywords + ``extra_keywords``, minus the generic gaming words unless the
    brand is a gaming brand (a Fortnite clip is not niche for G2G sports or vtubers: TT-NICHE-1).
    Unknown brand (a new batch brand not yet listed): ``extra_keywords`` as they are.
    Off-limits brands always return an empty set.
    """
    if _is_off_limits_brand(brand):
        return set()
    extra = {" ".join(str(k).lower().split()) for k in (extra_keywords or []) if str(k).strip()}
    entry = _brand_entry(brand)
    if entry is None:
        return extra
    terms = set(entry["keywords"])
    for c in [entry["main"], *entry["fan_pages"], *entry["related"]]:
        if c.get("name"):
            terms.add(" ".join(c["name"].lower().split()))
        if c.get("handle"):
            terms.add(norm_handle(c["handle"]))
    if entry["gaming"]:
        terms |= extra
    else:
        terms |= extra - set(GAMING_WORDS)
    return {t for t in terms if t}


def _seed_handle_set(entry: dict[str, Any]) -> set[str]:
    plat_map = entry.get("platform_seeds") or {}
    handles: set[str] = set()
    for seeds in plat_map.values():
        for seed in seeds:
            for raw in (
                seed.get("handle"),
                *(seed.get("alternate_handles") or ()),
                *(seed.get("legacy_alternate_handles") or ()),
            ):
                clean = norm_handle(str(raw or ""))
                if clean:
                    handles.add(clean)
    return handles


def _fan_page_hit_reason(text: str, entry: dict[str, Any]) -> str:
    handles = [norm_handle(c.get("handle") or "") for c in [entry["main"], *entry["fan_pages"]]]
    tokens = [h for h in handles if len(h) >= _FAN_TOKEN_MIN]
    roots = _auto_compound_roots(entry)
    patterns = [re.compile(p, re.I) for p in (entry.get("fan_handle_patterns") or ())]
    if not tokens and not roots and not patterns:
        return ""
    cleaned = _INVISIBLE_RE.sub("", unicodedata.normalize("NFKC", text or ""))
    words = re.findall(r"[a-z0-9_.]+", cleaned.lower())
    for w in words:
        glued = w.replace("_", "").replace(".", "")
        for tok in tokens:
            if tok in glued:
                return f"fan:{tok}"
        for root in roots:
            if root in glued:
                return f"compound:{root}"
        parts = [p for p in re.split(r"[_.]+", w) if p]
        for pat in patterns:
            if pat.search(glued) or any(pat.search(part) for part in parts):
                return f"fan_handle:{w}"
    return ""


def _fan_page_hit(text: str, entry: dict[str, Any]) -> bool:
    return bool(_fan_page_hit_reason(text, entry))


_COOCCUR_GENERIC_ONLY = frozenset({"ina", "fauna", "gigi", "ollie", "zeta", "miko", "mio", "nene"})


def _cooccur_hit(text: str, entry: dict[str, Any]) -> str:
    groups = entry.get("cooccur_groups") or ()
    if not groups:
        return ""
    words = set(re.findall(r"[a-z0-9]+", normalize_niche_text(text)))
    if not words:
        return ""
    for group in groups:
        hits = sorted(words & set(group))
        if len(hits) >= 2 and any(h not in _COOCCUR_GENERIC_ONLY for h in hits):
            return f"cooccur:{'+'.join(hits[:3])}"
    return ""


def _camel_safe_terms(terms: set[str], entry: dict[str, Any] | None = None) -> set[str]:
    """Terms safe to match after splitting CamelCase (blocks short generic words like holo/speed/timmy)."""
    allowed_short = (
        entry["camel_split_allowed_short"]
        if entry is not None and entry.get("camel_split_allowed_short") is not None
        else _CAMEL_SPLIT_ALLOWED_SHORT
    )
    out: set[str] = set()
    for t in terms:
        nt = normalize_niche_text(t)
        if not nt:
            continue
        if " " in nt or len(nt) >= 6 or nt in allowed_short or not nt.isascii():
            out.add(t)
    return out


def _match_text_static(
    search_text: str,
    entry: dict[str, Any] | None,
    terms: set[str],
) -> str:
    """Evaluate ``search_text`` (plus guarded camelCase-split form for compound-enabled brands) against static rules."""
    if not (search_text or "").strip():
        return ""
    allow_camel = bool(entry is not None and entry.get("compound_roots"))
    camel_split = split_camel_text(search_text) if allow_camel else search_text
    has_camel = allow_camel and camel_split != search_text
    if entry is not None:
        if (fan_reason := _fan_page_hit_reason(search_text, entry)):
            return fan_reason
        if has_camel and (fan_reason := _fan_page_hit_reason(camel_split, entry)):
            return fan_reason
    if terms:
        if (kw := niche_match(search_text, terms)):
            return f"kw:{kw}"
        if has_camel:
            safe_terms = _camel_safe_terms(terms, entry)
            if safe_terms and (kw := niche_match(camel_split, safe_terms)):
                return f"kw:{kw}"
    if entry is not None:
        if (co_reason := _cooccur_hit(search_text, entry)):
            return co_reason
        if has_camel and (co_reason := _cooccur_hit(camel_split, entry)):
            return co_reason
    return ""


def niche_reason(
    text: str,
    brand: str,
    extra_keywords: set[str] | list[str] | None = None,
    *,
    creator_handle: str = "",
    learned_handles: set[str] | frozenset[str] | None = None,
    ocr_text: str = "",
) -> str:
    """Return a concise match reason when ``text`` belongs to ``brand``'s niche, else empty string."""
    if _is_off_limits_brand(brand):
        return ""
    if not (text or "").strip() and not (creator_handle or "").strip() and not (ocr_text or "").strip():
        return ""
    entry = _brand_entry(brand)
    clean_creator = norm_handle(creator_handle)
    if entry is not None and clean_creator and clean_creator in _seed_handle_set(entry):
        return f"seed_handle:{clean_creator}"
    search_text = f"{creator_handle} {text}".strip() if creator_handle else (text or "")
    terms = niche_terms(brand, extra_keywords)
    if (static_reason := _match_text_static(search_text, entry, terms)):
        return static_reason
    if learned_handles and clean_creator:
        norm_learned = {norm_handle(h) for h in learned_handles if norm_handle(h)}
        if clean_creator in norm_learned:
            return f"learned:{clean_creator}"
    clean_ocr = (ocr_text or "").strip()
    if clean_ocr:
        if (ocr_static := _match_text_static(clean_ocr, entry, terms)):
            return f"ocr:{ocr_static}"
        if entry is not None and (ocr_fuzzy := _ocr_fuzzy_hit(clean_ocr, entry)):
            return f"ocr:{ocr_fuzzy}"
    return ""


def is_niche(
    text: str,
    brand: str,
    extra_keywords: set[str] | list[str] | None = None,
    *,
    creator_handle: str = "",
    learned_handles: set[str] | frozenset[str] | None = None,
    ocr_text: str = "",
) -> bool:
    """True when a clip's caption + creator ``text`` belongs to ``brand``'s niche (empty text -> False)."""
    return bool(
        niche_reason(
            text,
            brand,
            extra_keywords,
            creator_handle=creator_handle,
            learned_handles=learned_handles,
            ocr_text=ocr_text,
        )
    )


_PLATFORM_ALIASES = {"ig": "instagram", "instagram": "instagram", "tt": "tiktok", "tiktok": "tiktok", "yt": "youtube", "youtube": "youtube"}


def seed_creators(brand: str, *, platform: str = "") -> list[dict[str, Any]]:
    """Seed creators for seed-and-steer search: optional platform seeds, then main, fan pages, and related."""
    entry = _brand_entry(brand)
    if entry is None:
        return []
    out: list[dict[str, Any]] = []
    norm_plat = _PLATFORM_ALIASES.get((platform or "").strip().lower(), "")
    if norm_plat:
        plat_map = entry.get("platform_seeds") or {}
        for c in plat_map.get(norm_plat, ()):
            out.append(
                {
                    "name": str(c.get("name") or ""),
                    "handle": norm_handle(str(c.get("handle") or "")),
                    "role": str(c.get("role") or "related"),
                    "verified_title": str(c.get("verified_title") or ""),
                    "alternate_handles": c.get("alternate_handles", ()),
                    "legacy_alternate_handles": c.get("legacy_alternate_handles"),
                }
            )
    for role, items in (("main", [entry["main"]]), ("fan_page", entry["fan_pages"]), ("related", entry["related"])):
        for c in items:
            out.append({"name": str(c.get("name") or ""), "handle": norm_handle(str(c.get("handle") or "")), "role": role})
    return out


def platform_seed_allowlist(brand: str, platform: str) -> dict[str, dict[str, Any]]:
    """Return the platform's seed identities, indexed by normalized handle."""
    entry = _brand_entry(brand)
    norm_plat = _PLATFORM_ALIASES.get((platform or "").strip().lower(), "")
    if entry is None or not norm_plat:
        return {}

    seeds = entry.get("platform_seeds", {}).get(norm_plat, ())
    allowed: dict[str, dict[str, Any]] = {}
    for seed in seeds:
        raw = seed["handle"]
        allowed[norm_handle(raw)] = {
            "name": seed["name"],
            "handle": raw,
            "verified_title": seed.get("verified_title", ""),
            "role": seed.get("role", "related"),
        }
    for seed in seeds:
        for raw in seed.get("alternate_handles", ()):
            allowed.setdefault(norm_handle(raw), {
                "name": seed["name"],
                "handle": raw,
                "verified_title": "",
                "role": seed.get("role", "related"),
            })
    return allowed
