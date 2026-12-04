"""The two things the robot cannot do alone (PLAN §5.4): a code from an inbox, and a human tap.

A job that hits one reports it as a `needs` event and waits. In step 1 the CLI asks on the terminal; from step 4
ClipMaker answers through its Telegram bot, so the same events carry the same fields.
"""

from __future__ import annotations


class RobotError(RuntimeError):
    """Something the robot cannot continue past, with a message meant for the log and the caller."""


class NeedsHuman(RobotError):
    """A CAPTCHA, a phone code, a selfie check: only the user can clear it."""

    def __init__(self, why: str, screenshot: str | None = None, wait_s: int = 900, scope: str = "brand") -> None:
        self.why = why
        self.screenshot = screenshot
        self.wait_s = wait_s
        self.scope = scope
        super().__init__(why)

    def as_event(self) -> dict[str, object]:
        body: dict[str, object] = {"t": "needs", "kind": "human", "why": self.why, "wait_s": self.wait_s,
                                   "scope": self.scope}
        if self.screenshot:
            body["screenshot"] = self.screenshot
        return body


class NonRecoverableStop(NeedsHuman):
    """A screen or phone state no recovery may touch (self-healing Guard 0): stop, never retry.

    `scope="brand"`: only this brand stops (a CAPTCHA, a password or 2FA prompt, a logged-out account).
    `scope="phone"`: the whole phone stops (battery under 30 %, temperature at or above 42.0 C).
    """

    def __init__(self, why: str, scope: str = "brand", kind: str = "", screenshot: str | None = None,
                 incident_dir: str | None = None, wait_s: int = 900) -> None:
        if scope not in ("brand", "phone"):
            raise ValueError(f"scope must be 'brand' or 'phone', not {scope!r}")
        super().__init__(why, screenshot=screenshot, wait_s=wait_s, scope=scope)
        self.kind = kind
        self.incident_dir = incident_dir

    def as_event(self) -> dict[str, object]:
        body = super().as_event()
        body["stop_kind"] = self.kind
        if self.incident_dir:
            body["incident_dir"] = self.incident_dir
        return body


class AbortPost(RobotError):
    """A refusal before Post that recovery cannot fix: the wrong video length, a photo on the trim
    screen, another account signed in. Retrying or restarting the app would only repeat it."""


class StepFailed(RobotError):
    """A step used up its recovery budget: the poster ends the post safely and says why."""

    def __init__(self, step: str, phase: str, reason: str, incident_dir: str | None = None,
                 attempts: list[dict[str, object]] | None = None) -> None:
        self.step = step
        self.phase = phase
        self.reason = reason
        self.incident_dir = incident_dir
        self.attempts = list(attempts or [])
        super().__init__(f"step {step!r} ({phase}) failed: {reason}")


class NeedsCode(RobotError):
    """A 6-digit code sent to the account's email."""

    def __init__(self, platform: str, email_account_id: str | None = None, sender: str | None = None, since: str | None = None) -> None:
        self.platform = platform
        self.email_account_id = email_account_id
        self.sender = sender
        self.since = since
        super().__init__(f"a code is needed for {platform}")

    def as_event(self) -> dict[str, object]:
        return {
            "t": "needs",
            "kind": "email_code",
            "platform": self.platform,
            "email_account_id": self.email_account_id,
            "sender": self.sender,
            "since": self.since,
        }
