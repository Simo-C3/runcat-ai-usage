import sys
from dataclasses import dataclass
from functools import lru_cache, partial
from pathlib import Path
from typing import Callable, List, Optional

import claude_accounts
from models import Usage
from profiles import Profile
from providers import claude_profile_key, collect_codex, collect_copilot
from providers.claude import fetch_claude_usage, load_claude_credential


UsageFetcher = Callable[[], Usage]
StateKeyResolver = Callable[[], str]


@dataclass(frozen=True)
class Service:
    key: str
    filename: str
    title: str
    symbol: str
    fetcher: Optional[UsageFetcher]
    state_key: StateKeyResolver
    profile: Profile = Profile()
    provider_name: str = ""
    config_attribute: str = ""
    sample_path: Optional[Path] = None

    @property
    def provider(self):
        return self.provider_name or self.key

    @property
    def quota_key(self):
        # Keep historical samples from different inputs separate on source changes.
        return self.key if self.profile.source == "oauth" else self.key + "-" + self.profile.source


def claude_service(home: Path, state_directory, name, profile) -> Service:
    key = profile.key("claude-code")

    # A catalog lives for one collection. Use the same login for cache lookup and HTTP.
    @lru_cache(maxsize=1)
    def credential():
        return load_claude_credential(home, profile.identifier)

    def state_key():
        if profile.source == "oauth":
            return "{}-{}".format(key, claude_profile_key(credential()))
        return key + "-" + profile.source

    return Service(
        key,
        "claude-code-{}.json".format(name) if name else "claude-code.json",
        profile.display_name("Claude Code", name),
        "staroflife",
        (lambda: fetch_claude_usage(credential())) if profile.source == "oauth" else None,
        state_key,
        profile,
        "claude-code",
        claude_accounts.ATTRIBUTE,
        claude_accounts.status_path(state_directory, profile) if profile.source == "statusline" else None,
    )


def services(home: Path, state_directory=None) -> List[Service]:
    """Build the provider catalog for a user's home directory."""
    try:
        profiles = claude_accounts.REGISTRY.load(state_directory) if state_directory else {"": Profile()}
    except (OSError, ValueError) as error:
        # A broken registry may have disabled OAuth. Do not silently read credentials.
        print("Invalid Claude profiles, using telemetry only: {}".format(error), file=sys.stderr)
        profiles = {"": Profile(source="telemetry")}
    return [
        *(claude_service(home, state_directory, name, profile) for name, profile in profiles.items()),
        Service(
            "codex",
            "codex.json",
            "Codex",
            "camera.aperture",
            partial(collect_codex, home),
            lambda: "codex",
        ),
        Service(
            "github-copilot",
            "github-copilot.json",
            "GitHub Copilot",
            "chevron.left.forwardslash.chevron.right",
            partial(collect_copilot, home),
            lambda: "github-copilot",
        ),
    ]
