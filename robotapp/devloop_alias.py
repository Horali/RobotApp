"""Unrelated ``@devloop.store`` alias generator and brand linker."""

from __future__ import annotations

import random
import re
import secrets
import uuid
from typing import Iterable, Sequence

from .errors import RobotError
from .login.common import check_account_allowed
from .login.devloop import DEVLOOP_DOMAIN
from .registry import Registry
from .secrets import Chameleon
from .warmup.plan import OFF_LIMITS_BRANDS

ALLOWED_ALIAS_PLATFORMS = frozenset({"tiktok", "instagram"})

_FIRST_WORDS = (
    "amber", "arbor", "ash", "aspen", "autumn", "baron", "birch", "blair", "breeze", "brent",
    "brook", "bryce", "caleb", "cedar", "claire", "clay", "clover", "cora", "dale", "dawn",
    "dean", "delia", "devon", "drew", "dylan", "elena", "eli", "ellis", "emery", "erin",
    "evan", "faye", "fern", "finn", "flora", "flynn", "gale", "glen", "grace", "grant",
    "hale", "hazel", "heath", "helen", "holly", "hugo", "iris", "ivan", "jade", "jasper",
    "joel", "jude", "june", "kai", "keith", "kieran", "lane", "laurel", "lena", "leo",
    "linden", "logan", "luca", "maeve", "maple", "maren", "miles", "milo", "mona", "morgan",
    "nadia", "naomi", "neal", "nolan", "nora", "olive", "owen", "paige", "parker", "pearl",
    "perry", "quinn", "reed", "reese", "robin", "rowan", "sage", "simon", "sora", "tessa",
    "toby", "vera", "wren", "zane",
)

_SECOND_WORDS = (
    "alder", "alpine", "anchor", "arch", "barton", "bay", "beacon", "beech", "bench", "ridge",
    "brookfield", "cairn", "canyon", "cape", "carter", "chase", "cliff", "coast", "cooper", "cove",
    "craig", "crest", "croft", "crossing", "cypress", "dawson", "delta", "downs", "dune", "elm",
    "falls", "field", "finch", "flint", "ford", "forge", "foster", "frost", "garner", "glade",
    "granton", "grove", "harbor", "hardy", "hart", "haven", "hayes", "hills", "hollow", "holt",
    "hurst", "inlet", "island", "kelly", "kemp", "knoll", "lake", "larch", "ledge", "lowe",
    "marsh", "meadow", "mercer", "mill", "moor", "nash", "north", "oak", "orchard", "palmer",
    "peak", "pier", "pine", "plain", "pond", "porter", "quail", "quarry", "ridgeway", "river",
    "shore", "slate", "slope", "spruce", "stone", "summit", "terrace", "thorn", "vale", "valley",
    "verge", "view", "ward", "well", "west", "wood", "york",
)

_FORBIDDEN_TOKENS = frozenset({
    "brand", "clip", "clips", "tiktok", "insta", "instagram", "youtube", "google", "gmail",
    "robot", "renbot", "admin", "root", "postmaster", "abuse", "hostmaster", "noreply",
    "support", "account", "acct", "bot", "user", "test", "devloop",
})


def _brand_tokens(brand_name: str) -> set[str]:
    raw = re.findall(r"[a-z0-9]+", (brand_name or "").lower())
    return {tok for tok in raw if len(tok) >= 3}


def _collect_existing_addresses(
    *,
    chameleon: Chameleon | None = None,
    registry: Registry | None = None,
    extra_existing: Iterable[str] = (),
) -> set[str]:
    seen = {str(x).strip().lower() for x in extra_existing if str(x).strip()}
    if chameleon is not None:
        for acct in chameleon.list_email_accounts():
            addr = str(acct.get("address") or "").strip().lower()
            if addr:
                seen.add(addr)
    if registry is not None:
        for brand in registry.brands():
            for acct in brand.accounts:
                addr = str(acct.get("email") or "").strip().lower()
                if addr:
                    seen.add(addr)
    return seen


def generate_devloop_alias(
    *,
    brand_name: str = "",
    existing: Iterable[str] = (),
    rng: random.Random | None = None,
) -> str:
    """Generate a random, realistic ``@devloop.store`` alias unrelated to ``brand_name``."""
    r = rng or secrets.SystemRandom()
    blocked = set(_FORBIDDEN_TOKENS) | _brand_tokens(brand_name)
    used = {str(a).strip().lower() for a in existing if str(a).strip()}

    for _ in range(500):
        w1 = r.choice(_FIRST_WORDS)
        w2 = r.choice(_SECOND_WORDS)
        if w1 == w2:
            continue
        sep = r.choice((".", "_", ""))
        suffix = str(r.randint(14, 98)) if r.random() < 0.75 else ""
        local = f"{w1}{sep}{w2}{suffix}".strip("._")
        if not (8 <= len(local) <= 28):
            continue
        if any(tok in local for tok in blocked):
            continue
        if re.search(r"(?:012|123|234|345|456|567|678|789)", local):
            continue
        address = f"{local}{DEVLOOP_DOMAIN}"
        if address not in used:
            return address

    raise RobotError("could not generate a unique @devloop.store alias after 500 attempts")


def create_and_link_alias(
    *,
    chameleon: Chameleon | None = None,
    registry: Registry | None = None,
    brand_id: str = "",
    brand_name: str = "",
    platforms: Sequence[str] = ("tiktok",),
    profile_ids: dict[str, str] | None = None,
    handle: str = "",
    notes: str = "",
    existing: Iterable[str] = (),
    rng: random.Random | None = None,
) -> dict[str, object]:
    """Create a random ``@devloop.store`` alias, save it in Chameleon, and link it to the brand."""
    plats = list(dict.fromkeys(str(p).strip().lower() for p in platforms if str(p).strip()))
    if not plats:
        raise RobotError("at least one platform (tiktok or instagram) is required")
    bad = [p for p in plats if p not in ALLOWED_ALIAS_PLATFORMS]
    if bad:
        raise RobotError(f"@devloop.store aliases only support tiktok/instagram, not {', '.join(bad)}")

    bid = brand_id.strip()
    if bid:
        bid_low = bid.lower()
        if bid_low in OFF_LIMITS_BRANDS or any(bid_low == b[:8] for b in OFF_LIMITS_BRANDS):
            raise RobotError(f"refusing protected GTA 6 Clips brand {bid}")
        check_account_allowed(profile_id=bid)

    pid_map = {str(k).strip().lower(): str(v).strip() for k, v in (profile_ids or {}).items() if str(v).strip()}
    for pid in pid_map.values():
        check_account_allowed(profile_id=pid)

    resolved_brand_name = brand_name.strip()
    if registry is not None and bid:
        brand = registry.brand(bid)
        if brand is not None:
            for acct in brand.accounts:
                check_account_allowed(
                    profile_id=str(acct.get("profile_id") or ""),
                    email=str(acct.get("email") or ""),
                )
            if not resolved_brand_name:
                resolved_brand_name = brand.name

    used = _collect_existing_addresses(chameleon=chameleon, registry=registry, extra_existing=existing)
    address = generate_devloop_alias(brand_name=resolved_brand_name, existing=used, rng=rng)

    if chameleon is not None:
        created = chameleon.create_email_account(address, provider="devloop", health="ok", notes=notes or "devloop alias")
        email_account_id = str(created.get("id") or "")
        if not email_account_id:
            raise RobotError("Chameleon did not return an id for the created email account")
        for plat in plats:
            pid = pid_map.get(plat, "")
            if pid:
                chameleon.assign_email_account(email_account_id, pid, plat)
    else:
        email_account_id = f"devloop-{uuid.uuid4().hex[:12]}"

    links: list[dict[str, str]] = []
    for plat in plats:
        pid = pid_map.get(plat, "")
        if registry is not None and brand_id:
            registry.link_account_email(
                brand_id,
                platform=plat,
                email_account_id=email_account_id,
                email=address,
                profile_id=pid,
                handle=handle,
            )
        links.append({"platform": plat, "profile_id": pid, "email_account_id": email_account_id})

    return {
        "address": address,
        "email_account_id": email_account_id,
        "brand_id": brand_id,
        "links": links,
    }
