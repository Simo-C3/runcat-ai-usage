import hashlib
import json
import subprocess
from pathlib import Path
from typing import Iterable, Optional

from models import STANDARD_WINDOWS, MonthlyUsage, Usage, UsageWindow, number, window_keys
from .common import HttpGet, JsonObject, ProviderError, fetch_json, object_value


def _credential_value(values: Iterable[JsonObject], keys: Iterable[str]) -> str:
    for value in values:
        for key in keys:
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate:
                return candidate
    return ""


def _claude_oauth(credential: JsonObject) -> JsonObject:
    oauth = object_value(credential.get("claudeAiOauth")) or credential
    access_token = _credential_value(
        (oauth,), ("accessToken", "access_token")
    )
    if not access_token:
        raise ProviderError("Claude OAuth credentials were not found")
    return oauth


def load_claude_credential(home: Path, config_id: str = "") -> JsonObject:
    credentials = subprocess.run(
        [
            "/usr/bin/security",
            "find-generic-password",
            "-s",
            "Claude Code-credentials" + ("-" + config_id if config_id else ""),
            "-w",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    return object_value(json.loads(credentials.stdout))


def claude_profile_key(credential: JsonObject) -> str:
    """Return a non-secret key that isolates state for a Claude sign-in."""
    oauth = _claude_oauth(credential)
    account_identifier = _credential_value(
        (oauth, credential),
        (
            "accountUuid",
            "account_uuid",
            "userUuid",
            "user_uuid",
            "email",
        ),
    )
    organization_identifier = _credential_value(
        (oauth, credential),
        (
            "organizationUuid",
            "organization_uuid",
        ),
    )
    # An organization alone does not identify a member. Preserve existing keys
    # for account IDs and token-only logins.
    fingerprint = account_identifier or _credential_value(
        (oauth, credential), ("refreshToken", "refresh_token", "accessToken", "access_token")
    )
    credential_identifier = (
        "account={};organization={}".format(fingerprint, organization_identifier)
        if account_identifier or organization_identifier else fingerprint
    )
    digest = hashlib.sha256(credential_identifier.encode("utf-8")).hexdigest()
    return digest[:16]


def claude_state_key(home: Path) -> str:
    """Return the cache/history key for the active Claude credentials."""
    return "claude-code-{}".format(claude_profile_key(load_claude_credential(home)))


def parse_claude_usage(payload: JsonObject) -> Usage:
    windows = []
    for key in window_keys(payload):
        window = object_value(payload.get(key))
        utilization = number(window.get("utilization"))
        if utilization is not None:
            windows.append(UsageWindow(key=key, percentage=utilization))
    extra_usage = object_value(payload.get("extra_usage"))
    monthly = _monthly_usage(extra_usage)
    if windows:
        return Usage(
            percentage=max((w.percentage for w in windows if w.key in STANDARD_WINDOWS),
                           default=max(w.percentage for w in windows)),
            windows=tuple(windows),
            monthly=monthly,
        )

    if monthly is None or (monthly.percentage is None and monthly.used_amount is None):
        raise ProviderError("Claude plan usage is unavailable")
    return Usage(
        percentage=monthly.percentage,
        used_amount=monthly.used_amount,
        limit_amount=monthly.limit_amount,
        amount_kind="currency",
        currency=monthly.currency,
        decimal_places=monthly.decimal_places,
        monthly=monthly,
    )


def _monthly_usage(extra_usage: JsonObject) -> Optional[MonthlyUsage]:
    used_minor = number(extra_usage.get("used_credits"))
    limit_minor = number(extra_usage.get("monthly_limit"))
    utilization = number(extra_usage.get("utilization"))
    is_enabled = extra_usage.get("is_enabled")
    has_values = (
        used_minor is not None or limit_minor is not None or utilization is not None
    )
    if not isinstance(is_enabled, bool) and not has_values:
        return None

    enabled = is_enabled if isinstance(is_enabled, bool) else True
    precision = number(extra_usage.get("decimal_places")) or 0
    if not 0 <= precision <= 6 or not float(precision).is_integer():
        raise ProviderError("Invalid Claude currency precision")
    decimal_places = int(precision)
    if used_minor is not None and used_minor < 0:
        raise ProviderError("Invalid Claude usage amount")
    if limit_minor is not None and limit_minor <= 0:
        limit_minor = None
    scale = 10 ** decimal_places
    percentage = (
        used_minor / limit_minor * 100
        if enabled and used_minor is not None and limit_minor
        else utilization if enabled else None
    )
    return MonthlyUsage(
        enabled=enabled,
        percentage=percentage,
        used_amount=used_minor / scale if enabled and used_minor is not None else None,
        limit_amount=limit_minor / scale if enabled and limit_minor is not None else None,
        currency=str(extra_usage.get("currency") or ""),
        decimal_places=decimal_places,
    )


def parse_statusline(payload: JsonObject, now: float) -> Optional[Usage]:
    """Extract only numeric usage fields. Never forward session or workspace data."""
    limits = object_value(object_value(payload).get("rate_limits"))

    windows = []
    for key in STANDARD_WINDOWS:
        window = object_value(limits.get(key))
        percentage = number(window.get("used_percentage"))
        if percentage is not None:
            windows.append(UsageWindow(key, percentage, number(window.get("resets_at"))))
    if windows:
        usage = Usage(max(w.percentage for w in windows), windows=tuple(windows)).active_at(now)
        if usage is not None:
            return usage

    spend = object_value(limits.get("spend_limit"))
    used = number(spend.get("used_usd"))
    limit = number(spend.get("limit_usd"))
    percentage = number(spend.get("used_percentage"))
    if used is not None and used < 0:
        raise ProviderError("Invalid gateway spend")
    if limit is not None and limit <= 0:
        limit = None
    if percentage is None and used is not None and limit:
        percentage = used / limit * 100
    if percentage is None and used is None:
        return None
    return Usage(percentage, used, limit, amount_kind="currency", currency="USD",
                 decimal_places=2, resets_at=number(spend.get("resets_at"))).active_at(now)


def collect_claude(home: Path, http_get: HttpGet = fetch_json) -> Usage:
    return fetch_claude_usage(load_claude_credential(home), http_get)


def fetch_claude_usage(credential: JsonObject, http_get: HttpGet = fetch_json) -> Usage:
    oauth = _claude_oauth(credential)
    access_token = _credential_value((oauth,), ("accessToken", "access_token"))
    payload = http_get(
        "https://api.anthropic.com/api/oauth/usage",
        {
            "Authorization": "Bearer {}".format(access_token),
            "anthropic-beta": "oauth-2025-04-20",
            "Accept": "application/json",
            "User-Agent": "claude-code",
        },
    )
    return parse_claude_usage(payload)
