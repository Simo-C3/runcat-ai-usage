"""Local Claude account labels and Claude Code's config-directory Keychain suffix."""

import hashlib
import json
import os
import re
import shlex
import sys
import time
from dataclasses import replace
from pathlib import Path

from output import rate_value
from profiles import Profile, ProfileRegistry
from providers.claude import parse_statusline
from storage import atomic_write_json, default_state_directory


ATTRIBUTE = "runcat.claude_config"
CONFIG_ID = re.compile(r"[0-9a-f]{8}")
REGISTRY = ProfileRegistry("claude-accounts.json", ("oauth", "telemetry", "statusline"), CONFIG_ID)


def config_id(directory: Path) -> str:
    # Match Claude Code's absolute CLAUDE_CONFIG_DIR spelling, including symlinks.
    return hashlib.sha256(str(directory).encode()).hexdigest()[:8]


def active_directory(home: Path) -> Path:
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    if not configured:
        return home / ".claude"
    # Claude Code hashes the value as written. Refuse spellings that would hash differently.
    if not os.path.isabs(configured) or os.path.normpath(configured) != configured:
        raise ValueError("Set CLAUDE_CONFIG_DIR to an absolute path without a trailing slash, "
                         "'.' or '..' segments: " + configured)
    return Path(configured)


def active_id(home: Path) -> str:
    directory = active_directory(home)
    return "" if directory == home / ".claude" else config_id(directory)


def registered_id(home: Path, state_directory=None) -> str:
    """The tag for the active directory, or "" (the default profile) when it is not registered."""
    identifier = active_id(home)
    if not identifier:
        return ""
    try:
        entries = REGISTRY.load(state_directory or default_state_directory(home))
    except (OSError, ValueError):
        return ""
    return identifier if any(p.identifier == identifier for p in entries.values()) else ""


def add_parser(commands):
    parser = commands.add_parser("claude", help="manage Claude Code profiles")
    actions = parser.add_subparsers(dest="action", required=True)
    add = actions.add_parser("add", help="register a CLAUDE_CONFIG_DIR")
    add.add_argument("name", help="short lowercase label for the RunCat file")
    add.add_argument("directory", type=Path)
    add.set_defaults(source="statusline")
    edit = actions.add_parser("set", help="change profile settings")
    status = actions.add_parser("statusline", help="read Claude Code status line JSON from stdin")
    status.add_argument("--quiet", action="store_true", help="suppress the status line text")
    for command in (edit, status):
        command.add_argument("name", nargs="?", default="", help="omit for the default profile")
    for command in (add, edit):
        command.add_argument("--source", choices=REGISTRY.sources,
                             help="new profiles default to statusline; oauth uses an unofficial endpoint")
        command.add_argument("--title", help="local RunCat display name")
        command.add_argument("--plan", help="optional local plan label")
    actions.add_parser("remove", help="stop tracking an account; keep existing files").add_argument("name")
    actions.add_parser("list", help="list Claude Code sources")


def status_path(directory, profile):
    return directory / "statusline" / (profile.key("claude-code") + ".json")


def configure(args, home, state_directory):
    entries = REGISTRY.load(state_directory)
    if args.action == "add":
        if args.name in entries:
            raise ValueError("Claude account label already registered")
        directory = Path(os.path.normpath(args.directory.expanduser().absolute()))
        if not directory.is_dir() or directory == home / ".claude":
            raise ValueError("Choose an existing, non-default Claude config directory")
        entries[args.name] = Profile(config_id(directory))
    elif args.action != "list" and args.name not in entries:
        raise ValueError("Unknown Claude account label")
    if args.action in ("add", "set"):
        updates = {k: getattr(args, k) for k in ("title", "source", "plan") if getattr(args, k) is not None}
        entries[args.name] = replace(entries[args.name], **updates)
    elif args.action == "remove":
        if not args.name:
            raise ValueError("Cannot remove the default profile")
        del entries[args.name]
    elif args.action == "statusline":
        profile = entries[args.name]
        if profile.source != "statusline":
            raise ValueError("Select --source statusline for this profile first")
        if profile.identifier != active_id(home):
            raise ValueError("CLAUDE_CONFIG_DIR does not match this Claude profile")
        now = time.time()
        usage = parse_statusline(json.load(sys.stdin), now)
        if usage is not None:
            atomic_write_json(status_path(state_directory, profile),
                              {"usage": usage.to_dict(), "fetched_at": now})
            if not args.quiet:
                print(rate_value(usage))
        return 0
    if args.action != "list":
        REGISTRY.save(state_directory, entries)
    if args.action == "add":
        print("Start Claude Code with CLAUDE_CONFIG_DIR={} (exactly this spelling).".format(
            shlex.quote(str(directory))))
    for name, profile in entries.items():
        filename = "claude-code-{}.json".format(name) if name else "claude-code.json"
        print("{} [{}] {}  {}".format(name or "(default)", profile.source,
                                     profile.display_name("Claude Code", name), filename))
    if args.action in ("add", "set") and args.source == "statusline":
        command = ["runcat-ai-usage"]
        if state_directory != home / "Library/Application Support/RunCat AI Usage/state":
            command.extend(["--state-dir", str(state_directory.absolute())])
        command.extend(["claude", "statusline"])
        if args.name:
            command.append(args.name)
        print("Claude Code settings.json:")
        print(json.dumps({"statusLine": {"type": "command", "command": shlex.join(command)}},
                         ensure_ascii=False))
    return 0
