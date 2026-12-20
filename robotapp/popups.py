"""Pop-up table and SAFE/DENY classifier (self-healing Stage 2a/2b).

Every known pop-up lives in ``popups.json`` next to this file; this module loads it and decides
what to do with a screen: tap a known safe control, press Back, or refuse.  Two rules keep it safe:

* a control is never tapped when its label is a publishing or destructive word (``DENY_WORDS``),
  and a known rule may never carry such a label either (``load_rules`` refuses the file);
* when the dialog text itself talks about discarding, deleting, paying or publishing, only a
  negative dismissal is allowed: ``OK`` and ``Got it`` are refused (the DENY-context guard).

``ui.clear_blockers`` is the only caller in the robot; the posters keep their signature.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Iterable, Optional

log = logging.getLogger("robotapp")

if TYPE_CHECKING:  # ui imports this module back at the bottom of its own file
    from .ui import Element, Screen

RULES_PATH = Path(__file__).resolve().with_name("popups.json")
SYSTEM_AUTO_HEAL_RULE_IDS: frozenset[str] = frozenset(
    {
        "android_xos_anr",
        "android_app_crash",
        "android_bg_anr",
        "android_anr",
        "tiktok_lockscreen_overlay",
        "android_perm_notif",
        "android_perm_media",
    }
)
_DIRECT_ADB_TAP_RULE_IDS: frozenset[str] = frozenset(
    {
        "tiktok_lockscreen_overlay",
        "android_perm_notif",
        "android_perm_media",
        "android_xos_anr",
        "android_app_crash",
        "android_bg_anr",
        "android_anr",
    }
)

# Ordered: the first label found on screen wins (2026-12-04, self-healing Stage 2b).
SAFE_DISMISS: tuple[str, ...] = (
    "not now", "skip", "no thanks", "maybe later", "later", "cancel", "got it", "dismiss", "close", "x", "ok",
)
# Everything in SAFE_DISMISS except the two that can also mean "yes": used when the dialog text
# mentions discarding, deleting, paying or publishing.
NEGATIVE_SAFE_DISMISS: tuple[str, ...] = (
    "not now", "skip", "no thanks", "maybe later", "later", "cancel", "dismiss", "close", "x",
)
DENY_WORDS: tuple[str, ...] = (
    "post", "share", "upload", "publish", "discard", "delete", "remove", "allow", "log out", "sign out",
    "buy", "subscribe", "pay", "report", "block", "next", "send", "confirm", "install", "update", "yes",
)
DENY_CONTEXT_WORDS: tuple[str, ...] = (
    "discard", "delete", "remove", "log out", "sign out", "buy", "subscribe", "pay", "post", "share",
    "upload", "publish",
)
# A known rule may never tap one of these, even if popups.json lists it: load_rules refuses the file.
HARD_DENY_WORDS: tuple[str, ...] = (
    "post", "share", "upload", "publish", "discard", "delete", "remove", "log out", "sign out", "buy",
    "subscribe", "pay", "report", "block",
)

_TAP_ACTIONS = ("tap_label", "open_and_back")
_ACTIONS = ("tap_label", "open_and_back", "tap_desc_prefix", "back")
_AFTER = (None, "leave_play", "resume_app")
_SYSTEM_ANR_MARKERS: tuple[str, ...] = (
    "process system",
    "system ui",
    "systemui",
    "android system",
    "system_server",
)
_SYSTEM_ANR_TITLE_RE = re.compile(
    r"\b(?:process\s+system|system\s*ui|systemui|android\s+system|system_server|system|android)\b"
)
_ANR_RESPONSE_PHRASES: tuple[str, ...] = (
    "isn't responding",
    "not responding",
)


def is_system_anr_screen(seen: Iterable["Element"]) -> bool:
    """True when visible dialog elements show an Android system / SystemUI ANR popup."""
    elems = list(seen)
    words = screen_text(elems)
    if not words or not any(p in words for p in _ANR_RESPONSE_PHRASES):
        return False
    anr_lines: list[str] = []
    for elem in elems:
        if is_system_ui(elem):
            continue
        for lbl in element_labels(elem):
            if any(p in lbl for p in _ANR_RESPONSE_PHRASES):
                anr_lines.append(lbl)
    named_lines = [
        line
        for line in anr_lines
        if any(line.replace(p, "").strip() for p in _ANR_RESPONSE_PHRASES if p in line)
    ]
    if named_lines:
        return any(_SYSTEM_ANR_TITLE_RE.search(line) for line in named_lines)
    return any(marker in words for marker in _SYSTEM_ANR_MARKERS)


def normalize(text: str) -> str:
    """Lowercase, curly apostrophes to straight ones, single spaces (the screen's own spelling)."""
    flat = (text or "").lower().replace("\u2019", "'").replace("\u2018", "'")
    return " ".join(flat.split())


def _word_pattern(words: Iterable[str]) -> re.Pattern[str]:
    return re.compile(r"\b(?:" + "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)) + r")\b")


_DENY_RE = _word_pattern(DENY_WORDS)
_HARD_DENY_RE = _word_pattern(HARD_DENY_WORDS)
_DENY_CONTEXT_RE = _word_pattern(DENY_CONTEXT_WORDS)


def element_labels(e: "Element") -> tuple[str, ...]:
    """The element's text and description as normalized labels, each once (text may repeat desc)."""
    out: list[str] = []
    for raw in (e.text, e.desc):
        label = normalize(raw or "")
        if label and label not in out:
            out.append(label)
    return tuple(out)


def screen_text(seen: Iterable["Element"]) -> str:
    """Everything readable on screen, normalized and joined (excluding SystemUI status bar entries)."""
    return " ".join(" ".join(element_labels(e)) for e in seen if (e.text or e.desc) and not is_system_ui(e))


def is_system_ui(e: "Element") -> bool:
    """Android's own navigation and system bars: never tapped, never counted as a pop-up button."""
    from .ui import is_system_nav  # imported here: ui imports this module back

    return (e.resource_id or "").startswith("com.android.systemui:") or is_system_nav(e)


def is_kept(e: "Element", keep_labels: tuple[str, ...]) -> bool:
    """True when the element belongs to the screen the flow expects (a `keep` word)."""
    keep = tuple(normalize(k) for k in keep_labels if k)
    if not keep:
        return False
    return any(k == label or k in label for label in element_labels(e) for k in keep)


def is_denied_label(label: str) -> bool:
    """True for a publishing/destructive button: exact match or a whole word inside the label."""
    text = normalize(label)
    return text in DENY_WORDS or bool(_DENY_RE.search(text))


def is_hard_denied_label(label: str) -> bool:
    """True for the worst buttons (Post, Discard, Delete...): no rule may ever tap them."""
    text = normalize(label)
    return text in HARD_DENY_WORDS or bool(_HARD_DENY_RE.search(text))


def has_deny_context(words: str) -> bool:
    """True when the dialog text itself mentions discarding, deleting, paying or publishing."""
    return bool(_DENY_CONTEXT_RE.search(normalize(words)))


@dataclass(frozen=True)
class PopupRule:
    id: str
    platforms: tuple[str, ...] = ("*",)
    match_any: tuple[str, ...] = ()
    match_all: tuple[str, ...] = ()
    match_all_labels: tuple[str, ...] = ()
    exclude_if: tuple[str, ...] = ()
    exclude_match_line: tuple[str, ...] = ()
    require_platform: bool = False
    action: str = "tap_label"
    labels: tuple[str, ...] = ()
    prefixes: tuple[str, ...] = ()
    fallback_back: bool = False
    after: Optional[str] = None
    max_per_post: Optional[int] = None
    sleep_s: float = 1.2

    def applies_to(self, platform: Optional[str]) -> bool:
        """A rule for one app never fires on another; `*` rules fire everywhere."""
        if self.require_platform:
            return platform is not None and platform.lower() in self.platforms
        if platform is None:
            return True
        return "*" in self.platforms or platform.lower() in self.platforms


@dataclass(frozen=True)
class PopupMatch:
    rule: PopupRule
    action: str                      # "tap" | "open_and_back" | "back"
    element: Optional["Element"]
    matched_label: str
    after: Optional[str]
    limit_reached: bool = False
    is_system_anr: bool = False


@dataclass(frozen=True)
class UnknownDecision:
    action: str                      # "tap" | "back"
    element: Optional["Element"]
    label: str
    reason: str                      # "safe_dismiss" | "deny_only_back"
    deny_context: bool


def _rule_from_dict(body: dict) -> PopupRule:
    unknown = set(body) - {f for f in PopupRule.__dataclass_fields__}
    if unknown:
        raise ValueError(f"pop-up rule {body.get('id')!r} has unknown fields: {sorted(unknown)}")
    action = body.get("action", "tap_label")
    if action not in _ACTIONS:
        raise ValueError(f"pop-up rule {body.get('id')!r} has an unknown action {action!r}")
    after = body.get("after")
    if after not in _AFTER:
        raise ValueError(f"pop-up rule {body.get('id')!r} has an unknown after {after!r}")
    rule = PopupRule(
        id=str(body["id"]),
        platforms=tuple(body.get("platforms") or ("*",)),
        match_any=tuple(normalize(x) for x in body.get("match_any") or ()),
        match_all=tuple(normalize(x) for x in body.get("match_all") or ()),
        match_all_labels=tuple(normalize(x) for x in body.get("match_all_labels") or ()),
        exclude_if=tuple(normalize(x) for x in body.get("exclude_if") or ()),
        exclude_match_line=tuple(normalize(x) for x in body.get("exclude_match_line") or ()),
        require_platform=bool(body.get("require_platform", False)),
        action=action,
        labels=tuple(body.get("labels") or ()),
        prefixes=tuple(normalize(x) for x in body.get("prefixes") or ()),
        fallback_back=bool(body.get("fallback_back", False)),
        after=after,
        max_per_post=body.get("max_per_post"),
        sleep_s=float(body.get("sleep_s", 1.2)),
    )
    if not (rule.match_any or rule.match_all or rule.match_all_labels or rule.prefixes):
        raise ValueError(f"pop-up rule {rule.id!r} has no trigger")
    for label in rule.labels:
        if normalize(label) == "discard" or is_hard_denied_label(label):
            raise ValueError(f"pop-up rule {rule.id!r} would tap a publishing/destructive label {label!r}")
    return rule


_CACHE: dict[Path, tuple[PopupRule, ...]] = {}


def load_rules(path: Optional[Path] = None) -> tuple[PopupRule, ...]:
    """The pop-up table, validated once per file (a bad rule stops the robot at import, not mid-post)."""
    target = Path(path) if path is not None else RULES_PATH
    if target not in _CACHE:
        body = json.loads(target.read_text(encoding="utf-8"))
        entries = body["rules"] if isinstance(body, dict) else body
        rules = tuple(_rule_from_dict(entry) for entry in entries)
        ids = [r.id for r in rules]
        if len(ids) != len(set(ids)):
            raise ValueError(f"duplicate pop-up rule ids in {target.name}")
        _CACHE[target] = rules
    return _CACHE[target]


def _triggered(rule: PopupRule, words: str, labels: set[str], seen: Optional[list["Element"]] = None) -> bool:
    if any(x in words for x in rule.exclude_if):
        return False
    if not all(x in words for x in rule.match_all):
        return False
    if rule.match_any and not any(x in words for x in rule.match_any):
        return False
    if not all(x in labels for x in rule.match_all_labels):
        return False
    if rule.exclude_match_line:
        matched_lines: list[str] = []
        if seen and rule.match_any:
            for elem in seen:
                if is_system_ui(elem):
                    continue
                for lbl in element_labels(elem):
                    if any(phrase in lbl for phrase in rule.match_any):
                        matched_lines.append(lbl)
        # Only scope exclusion to the ANR title line when the line itself names an app
        # (e.g. "Google Play services isn't responding"). If a layout splits the app name
        # from "isn't responding", stay conservative and check the whole screen text.
        named_lines = [
            line for line in matched_lines
            if any(line.replace(phrase, "").strip() for phrase in rule.match_any if phrase in line)
        ]
        check_target = " ".join(named_lines) if named_lines else words
        if any(x in check_target for x in rule.exclude_match_line):
            return False
    return True


def _tappable(e: "Element", keep_labels: tuple[str, ...]) -> bool:
    """An enabled control the robot may touch: not system UI, not the expected screen, not destructive."""
    if not e.enabled or is_system_ui(e) or is_kept(e, keep_labels):
        return False
    return not any(is_hard_denied_label(label) for label in element_labels(e))


def match_known(seen: list["Element"], *, platform: Optional[str] = None, keep_labels: tuple[str, ...] = (),
                counts: Optional[dict[str, int]] = None, rules: Optional[tuple[PopupRule, ...]] = None) -> Optional[PopupMatch]:
    """Stage 2a: the first known pop-up on screen, and what to do with it (None: nothing known)."""
    words = screen_text(seen)
    labels = {label for e in seen if e.enabled for label in element_labels(e)}
    sys_anr = is_system_anr_screen(seen)
    for rule in load_rules() if rules is None else rules:
        if sys_anr and rule.id != "android_anr":
            continue
        if not rule.applies_to(platform) or not _triggered(rule, words, labels, seen=seen):
            continue
        if rule.max_per_post is not None and counts is not None and counts.get(rule.id, 0) >= rule.max_per_post:
            return PopupMatch(rule, "limit_reached", None, "", rule.after, limit_reached=True, is_system_anr=sys_anr)
        if rule.id == "android_anr" and sys_anr:
            # Hard safety rule: NEVER tap "Close app" on Process system / System UI ANR.
            wait_btn = _by_label(seen, ("Wait",), keep_labels)
            if wait_btn is None:
                wait_btn = next(
                    (
                        e
                        for e in seen
                        if _tappable(e, keep_labels)
                        and (e.resource_id or "").strip().lower() == "android:id/aerr_wait"
                    ),
                    None,
                )
            if wait_btn is not None:
                return PopupMatch(rule, "tap", wait_btn, "wait", rule.after, is_system_anr=True)
            return PopupMatch(rule, "back", None, "back", rule.after, is_system_anr=True)
        if rule.action == "back":
            return PopupMatch(rule, "back", None, "back", rule.after)
        if rule.action == "tap_desc_prefix":
            found = _by_desc_prefix(seen, rule, keep_labels)
            if found is not None:
                return PopupMatch(rule, "tap", found, normalize(found.desc or found.text), rule.after)
            continue
        found = _by_label(seen, rule.labels, keep_labels)
        if found is not None:
            action = "open_and_back" if rule.action == "open_and_back" else "tap"
            return PopupMatch(rule, action, found, normalize(_label_of(found, rule.labels)), rule.after)
        if rule.fallback_back:
            return PopupMatch(rule, "back", None, "back", rule.after)
    return None


def _by_label(seen: list["Element"], wanted: tuple[str, ...], keep_labels: tuple[str, ...]) -> Optional["Element"]:
    for want in wanted:
        target = normalize(want)
        for e in seen:
            # The candidate must be a button the robot may touch: a rule that names "Discard" only
            # recognises the dialog; the next candidate is the one tapped.
            if _tappable(e, keep_labels) and target in element_labels(e) and not is_hard_denied_label(target):
                return e
    return None


def _by_desc_prefix(seen: list["Element"], rule: PopupRule, keep_labels: tuple[str, ...]) -> Optional["Element"]:
    for e in seen:
        if not _tappable(e, keep_labels):
            continue
        desc = normalize(e.desc or "")
        if any(desc.startswith(prefix) for prefix in rule.prefixes):
            return e
        if any(normalize(label) in element_labels(e) for label in rule.labels):
            return e
    return None


def _label_of(e: "Element", wanted: tuple[str, ...]) -> str:
    labels = element_labels(e)
    for want in wanted:
        if normalize(want) in labels:
            return want
    return labels[0] if labels else ""


def classify_unknown(seen: list["Element"], *, keep_labels: tuple[str, ...] = (), allow_unknown_dismiss: bool = True,
                     back_if_deny_only: bool = True) -> Optional[UnknownDecision]:
    """Stage 2b: a dialog no rule knows. Only a safe dismissal or Back, never a publishing control."""
    if not allow_unknown_dismiss:
        return None
    deny_context = has_deny_context(screen_text(seen))
    allowed = NEGATIVE_SAFE_DISMISS if deny_context else SAFE_DISMISS
    candidates = [e for e in seen if e.enabled and not is_system_ui(e) and not is_kept(e, keep_labels)]
    for want in allowed:
        for e in candidates:
            if want in element_labels(e) and not any(is_denied_label(label) for label in element_labels(e)):
                return UnknownDecision("tap", e, want, "safe_dismiss", deny_context)
    if back_if_deny_only:
        refused = [e for e in candidates
                   if any(is_denied_label(label) for label in element_labels(e))
                   or (deny_context and any(label in ("ok", "got it") for label in element_labels(e)))]
        if refused:
            return UnknownDecision("back", None, "back", "deny_only_back", deny_context)
    return None


def execute_known(screen: "Screen", match: PopupMatch, *, counts: Optional[dict[str, int]] = None,
                  sleep: Callable[[float], None] = time.sleep, phone=None,
                  seen: Optional[list["Element"]] = None) -> Optional[str]:
    """Do the matched rule's action. Returns what was done (for the log), or None when it hit its cap."""
    if match.limit_reached:
        return None
    if counts is not None:
        counts[match.rule.id] = counts.get(match.rule.id, 0) + 1
    target_phone = phone if phone is not None else getattr(screen, "phone", None)
    if match.action in ("tap", "open_and_back") and match.element is not None:
        # 2026-12-10: XOS `com.hoffnung` lock-screen overlay dialogs and Android PermissionController
        # dialogs can reject virtual u2 touches (`rejectTime`), while plain `adb shell input tap`
        # clears them immediately.
        if (
            match.rule.id in _DIRECT_ADB_TAP_RULE_IDS
            and target_phone is not None
            and match.element.bounds != (0, 0, 0, 0)
            and _confirm_direct_adb_tap(target_phone, match.element, seen=seen)
        ):
            cx, cy = match.element.center
            target_phone.shell(f"input tap {cx} {cy}", timeout=10)
        else:
            screen.tap(match.element)
        sleep(match.rule.sleep_s)
        if match.action == "open_and_back":
            screen.press_back()
            sleep(1.2)
    else:
        screen.press_back()
        sleep(match.rule.sleep_s)
    if match.is_system_anr:
        health_guard = getattr(screen, "health_guard", None) or getattr(target_phone, "health_guard", None)
        recorder = getattr(health_guard, "record_system_anr", None)
        if callable(recorder):
            recorder("popup", f"{match.rule.id}: {match.matched_label}")
    return f"{match.rule.id}: {match.matched_label}"


def execute_unknown(screen: "Screen", decision: UnknownDecision, *, sleep: Callable[[float], None] = time.sleep,
                    on_unknown: Optional[Callable[[UnknownDecision], None]] = None) -> str:
    """Do the Stage 2b decision and tell the caller (Commit 2 logs it to new_popups.jsonl)."""
    if decision.action == "tap" and decision.element is not None:
        screen.tap(decision.element)
        sleep(1.2)
        done = f"dismissed: {decision.label}"
    else:
        screen.press_back()
        sleep(1.2)
        done = "unknown dialog: back"
    if on_unknown is not None:
        on_unknown(decision)
    return done


_APP_CONTENT_RES_PREFIXES: tuple[str, ...] = (
    "com.zhiliaoapp.",
    "com.ss.android.",
    "com.instagram.",
    "com.google.android.youtube",
)
_SYSTEM_DIALOG_RES_MARKERS: tuple[str, ...] = (
    "android:id/alerttitle",
    "android:id/aerr_",
    "android:id/parentpanel",
    "android:id/button1",
    "android:id/button2",
    "android:id/resolver_list",
    "android:id/message",
    "com.android.permissioncontroller:",
    "com.google.android.permissioncontroller:",
    "com.android.packageinstaller:",
    "com.hoffnung:",
    "com.transsion.",
    "aerr_close",
    "aerr_wait",
    "alerttitle",
    "permission_deny_button",
    "permission_allow_button",
)
_SYSTEM_DIALOG_WINDOW_RE = re.compile(
    r"Application Not Responding|Application Error|permissioncontroller|packageinstaller"
    r"|com\.hoffnung|com\.transsion\.|ChooserActivity|ResolverActivity|UsbModeChooser|UsbResolver"
    r"|(?<![\w.])android/|\bu\d+\s+android\b",
    re.I,
)


def _has_explicit_system_dialog_marker(elements: Iterable["Element"]) -> bool:
    for e in elements:
        rid = (e.resource_id or "").strip().lower()
        if rid and any(marker.lower() in rid for marker in _SYSTEM_DIALOG_RES_MARKERS):
            return True
    return False


def _confirm_direct_adb_tap(target_phone, element: "Element", *, seen: Optional[list["Element"]] = None) -> bool:
    """Confirm a real system/ANR/chooser/permission dialog before bypassing GuardedScreen with raw `input tap`."""
    from .adb import AdbPhone, _is_fatal_adb_guard

    el_rid = (element.resource_id or "").strip().lower()
    if el_rid.startswith(_APP_CONTENT_RES_PREFIXES):
        return False
    focused_fn = getattr(target_phone, "focused_window", None)
    focus = ""
    if callable(focused_fn):
        try:
            focus = (focused_fn() or "").strip()
        except Exception as exc:  # noqa: BLE001
            if _is_fatal_adb_guard(exc):
                raise
            focus = ""
    if focus:
        return bool(_SYSTEM_DIALOG_WINDOW_RE.search(focus))
    candidates = [element, *(seen or ())]
    if _has_explicit_system_dialog_marker(candidates):
        return True
    if isinstance(target_phone, AdbPhone):
        return False
    if seen is not None:
        return _is_system_dialog_tree(seen)
    return True


def _is_system_dialog_tree(seen: list["Element"]) -> bool:
    """True unless the screen contains third-party app UI with zero explicit Android system dialog markers."""
    has_app_ids = False
    for e in seen:
        rid = (e.resource_id or "").strip().lower()
        if not rid:
            continue
        if any(marker.lower() in rid for marker in _SYSTEM_DIALOG_RES_MARKERS):
            return True
        if rid.startswith(_APP_CONTENT_RES_PREFIXES):
            has_app_ids = True
    return not has_app_ids


def auto_dismiss_system_popup(
    screen: "Screen",
    seen: list["Element"],
    *,
    sleep: Callable[[float], None] = time.sleep,
    phone=None,
) -> Optional[str]:
    """Auto-heal unmistakable OS crash/ANR/lockscreen-overlay popups on any screen read.

    Only rules in ``SYSTEM_AUTO_HEAL_RULE_IDS`` are evaluated, so normal app screens, login forms,
    CAPTCHAs, and publishing buttons are never touched.
    """
    if not seen or getattr(screen, "_disable_system_auto_dismiss", False):
        return None
    if not _is_system_dialog_tree(seen):
        return None
    sys_rules = tuple(r for r in load_rules() if r.id in SYSTEM_AUTO_HEAL_RULE_IDS)
    if not sys_rules:
        return None
    match = match_known(seen, platform=None, keep_labels=(), rules=sys_rules)
    if match is None:
        return None
    done = execute_known(screen, match, sleep=sleep, phone=phone, seen=seen)
    if done:
        snippet = screen_text(seen)[:160]
        log.warning("self-heal: dismissed system popup (%s) [screen=%r]", done, snippet)
    return done


def clear_blockers(screen: "Screen", seen: list["Element"], keep: tuple[str, ...] = (), *, platform: Optional[str] = None,
                   allow_unknown_dismiss: bool = True, fallback_back: bool = False,
                   counts: Optional[dict[str, int]] = None, sleep: Callable[[float], None] = time.sleep,
                   on_unknown: Optional[Callable[[UnknownDecision], None]] = None) -> Optional[str]:
    """Close one pop-up: a known rule first, then the safe/deny classifier. Returns what was done."""
    match = match_known(seen, platform=platform, keep_labels=keep, counts=counts)
    if match is not None:
        return execute_known(screen, match, counts=counts, sleep=sleep, seen=seen)
    decision = classify_unknown(seen, keep_labels=keep, allow_unknown_dismiss=allow_unknown_dismiss,
                                back_if_deny_only=fallback_back)
    if decision is not None:
        return execute_unknown(screen, decision, sleep=sleep, on_unknown=on_unknown)
    return None
