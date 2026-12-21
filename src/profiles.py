"""Provider-independent local profile metadata. Never store sign-in credentials here."""

import re
from dataclasses import asdict, dataclass
from pathlib import Path

from storage import atomic_write_json, read_object


LABEL = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")


@dataclass(frozen=True)
class Profile:
    identifier: str = ""
    source: str = "oauth"
    title: str = ""
    plan: str = ""

    def display_name(self, provider_title, name):
        title = self.title or ("{} ({})".format(provider_title, name) if name else provider_title)
        return "{} · {}".format(title, self.plan) if self.plan else title

    def key(self, provider):
        return "{}-{}".format(provider, self.identifier) if self.identifier else provider


@dataclass(frozen=True)
class ProfileRegistry:
    filename: str
    sources: tuple
    identifier_pattern: re.Pattern

    def validate(self, entries):
        identifiers = set()
        for name, profile in entries.items():
            if name and not LABEL.fullmatch(name):
                raise ValueError("Use 1-48 lowercase letters, digits, - or _, starting with a letter or digit")
            if profile.source not in self.sources:
                raise ValueError("Unsupported profile source")
            if not isinstance(profile.identifier, str):
                raise ValueError("Invalid profile identifier")
            if name and not self.identifier_pattern.fullmatch(profile.identifier):
                raise ValueError("Invalid profile identifier")
            if not name and profile.identifier:
                raise ValueError("Invalid profile identifier")
            if profile.identifier in identifiers:
                raise ValueError("Profile directory already registered")
            identifiers.add(profile.identifier)
            for field in (profile.title, profile.plan):
                if not isinstance(field, str) or (field and (
                    len(field) > 80 or not field.isprintable() or not field.strip()
                )):
                    raise ValueError("Use at most 80 printable characters for title and plan")

    def load(self, directory: Path):
        path = directory / self.filename
        entries = {"": Profile()}
        # Only a missing registry selects the legacy OAuth default. A broken
        # link still has a directory entry, and access errors must propagate.
        try:
            path.lstat()
        except FileNotFoundError:
            return entries
        data = read_object(path)
        if data is None:
            raise ValueError("Invalid " + self.filename)
        for name, value in data.items():
            # Original registries map labels directly to Keychain suffixes.
            if isinstance(value, str):
                value = {"identifier": value}
            if not isinstance(value, dict) or "identifier" not in value or set(value) - {
                "identifier", "title", "source", "plan"
            }:
                raise ValueError("Invalid profile in " + self.filename)
            entries[name] = Profile(**value)
        self.validate(entries)
        return entries

    def save(self, directory, entries):
        self.validate(entries)
        atomic_write_json(directory / self.filename, {
            name: asdict(profile) for name, profile in entries.items() if name or profile != Profile()
        })
