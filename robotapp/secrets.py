"""Chameleon (CustomBrowser) is where the accounts' secrets live. This is the only way the robot reads one.

Rules from the plan (§5.1): a secret is fetched **at the moment it is typed**, kept in memory, and dropped right
after. It never goes into the repo, a file, a log, an event, an exception or a screenshot. So every method here
returns a `Secret`, whose `str()` is `***`; only the typing code calls `.reveal()`.

Endpoints used:
  GET /v1/profiles/:id/platform-password?platform=tiktok|instagram   (built for this robot, PLAN §5.1)
  GET /v1/proxies/:id?include_secrets=true                            (proxy login for sing-box)
  GET /v1/email-accounts/:id/password                                 (Gmail password, for Google sign-in)
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from .log import Secret


class ChameleonError(RuntimeError):
    pass


class NotSaved(ChameleonError):
    """The secret exists in Chameleon's world but was never saved: the user has to add it."""


class Chameleon:
    def __init__(self, base_url: str, token: str, timeout: float = 15.0) -> None:
        self.base_url = base_url.rstrip("/")
        self._token = token
        self.timeout = timeout

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        if not self._token:
            raise ChameleonError("CHAMELEON_TOKEN is not set in .env: the robot cannot read any secret")
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            message = ""
            try:
                message = str(json.loads(raw).get("error", ""))
            except ValueError:
                pass
            if exc.code == 404:
                raise NotSaved(message or f"not saved in Chameleon ({path})") from None
            raise ChameleonError(f"Chameleon answered {exc.code}: {message or 'no message'}") from None
        except urllib.error.URLError as exc:
            raise ChameleonError(f"Chameleon is not reachable at {self.base_url} ({exc.reason})") from None

    def _get(self, path: str) -> dict:
        return self._request("GET", path)

    # -- what the robot needs ----------------------------------------------------------------------
    def platform_password(self, profile_id: str, platform: str) -> Secret:
        """TikTok or Instagram password of a brand profile. YouTube has none (it uses the Gmail one)."""
        body = self._get(f"/v1/profiles/{profile_id}/platform-password?platform={platform}")
        password = body.get("password")
        if not password:
            raise NotSaved(f"no {platform} password saved for profile {profile_id}")
        return Secret(str(password))

    def proxy(self, proxy_id: str) -> dict:
        """Proxy details including its login, for writing the sing-box config. The password is a Secret."""
        body = self._get(f"/v1/proxies/{proxy_id}?include_secrets=true")
        if body.get("password"):
            body["password"] = Secret(str(body["password"]))
        return body

    def email_password(self, account_id: str) -> Secret:
        body = self._get(f"/v1/email-accounts/{account_id}/password")
        password = body.get("password")
        if not password:
            raise NotSaved(f"no password saved for email account {account_id}")
        return Secret(str(password))

    def login_identity(self, profile_id: str, platform: str | None = None) -> tuple[str | None, str | None]:
        """(the email address, the email account id) assigned to a brand profile, or (None, None).

        This is the login name of an account: the email Chameleon links to the profile. The plan's
        callers pass Chameleon ids, not secrets; the robot looks the name up instead of asking.
        """
        items = self._get("/v1/email-accounts").get("items") or []
        for account in items:
            for assignment in account.get("assignments") or []:
                if assignment.get("brand_profile_id") != profile_id:
                    continue
                if platform and assignment.get("platform") not in (platform, "gmail", None):
                    continue
                return account.get("address"), account.get("id")
        return None, None

    def email_account_by_address(self, email: str) -> dict | None:
        """Look up a Chameleon email account record by address (case-insensitive)."""
        needle = email.strip().lower()
        if not needle:
            return None
        items = self._get("/v1/email-accounts").get("items") or []
        for account in items:
            if str(account.get("address") or "").strip().lower() == needle:
                return account
        return None

    def resolve_account_from_chameleon(
        self,
        *,
        email: str = "",
        profile_id: str = "",
        platform: str = "",
    ) -> tuple[str, str, str]:
        """Resolve `(email, email_account_id, profile_id)` from Chameleon when `--email` or `--profile-id` is set."""
        target_plat = "youtube" if platform == "google" else platform
        if profile_id:
            addr, acct_id = self.login_identity(profile_id, target_plat or None)
            return (email or addr or "", acct_id or "", profile_id)
        item = self.email_account_by_address(email)
        if item is None:
            return (email, "", "")
        acct_id = str(item.get("id") or "")
        assignments = [a for a in (item.get("assignments") or []) if isinstance(a, dict)]
        matched_profile = ""
        for active_only in (True, False):
            for assignment in assignments:
                if active_only and assignment.get("ended_at") is not None:
                    continue
                if target_plat and assignment.get("platform") != target_plat:
                    continue
                pid = str(assignment.get("brand_profile_id") or "")
                if pid:
                    matched_profile = pid
                    break
            if matched_profile:
                break
        if not matched_profile and platform == "google":
            for assignment in assignments:
                if assignment.get("ended_at") is None and assignment.get("brand_profile_id"):
                    matched_profile = str(assignment["brand_profile_id"])
                    break
        return (email or str(item.get("address") or ""), acct_id, matched_profile)

    def list_email_accounts(self) -> list[dict]:
        """Return all email account records saved in Chameleon."""
        return list(self._get("/v1/email-accounts").get("items") or [])

    def create_email_account(
        self,
        address: str,
        *,
        provider: str = "devloop",
        health: str = "ok",
        notes: str = "",
    ) -> dict:
        """Register a new email account in Chameleon, falling back if an older daemon rejects ``provider``."""
        payload: dict[str, object] = {"address": address.strip().lower(), "health": health}
        if provider:
            payload["provider"] = provider
        if notes:
            payload["notes"] = notes
        try:
            return self._request("POST", "/v1/email-accounts", payload)
        except ChameleonError as exc:
            if provider and "400" in str(exc) and "provider" in str(exc).lower():
                payload.pop("provider", None)
                return self._request("POST", "/v1/email-accounts", payload)
            raise

    def assign_email_account(self, email_account_id: str, brand_profile_id: str, platform: str) -> dict:
        """Link an email account to a brand platform profile in Chameleon."""
        return self._request(
            "POST",
            "/v1/email-assignments",
            {
                "email_account_id": email_account_id,
                "brand_profile_id": brand_profile_id,
                "platform": platform,
            },
        )

    def health(self) -> dict:
        return self._get("/v1/health")
