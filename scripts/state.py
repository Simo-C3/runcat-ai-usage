"""Prepare and purge local state for the installer and uninstaller."""

import errno
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import stat
import sys
import tempfile
from xml.parsers.expat import ExpatError


# Only these names are reserved inside a new, installer-created state directory.
FILES = {
    ".": r"(?:history|telemetry)\.db(?:-wal|-shm|-journal)?|(?:display|claude-accounts|profile-snapshots)\.json",
    "cache": r"(?:codex|github-copilot|claude-code(?:(?:-[0-9a-f]{8})?-[0-9a-f]{16})?)\.json",
    "statusline": r"claude-code(?:-[0-9a-f]{8})?\.json",
    "collector-queue": r"exporter_otlp_http_runcat_metrics",
}


def identity(info):
    return [info.st_dev, info.st_ino, getattr(info, "st_birthtime", None)]


def prepare(state, support):
    try:
        state.mkdir(mode=0o700, parents=True)
    except FileExistsError:
        if not state.is_dir():
            raise
        # Reinstallation must never claim an existing directory.
        return
    if state == support / "state" or not state.is_absolute():
        return
    record = {"path": str(state)}
    for name in FILES:
        directory = state / name
        if name != ".":
            directory.mkdir(mode=0o700)
        record[name] = identity(directory.lstat())
    with tempfile.NamedTemporaryFile(mode="w", dir=support, delete=False) as target:
        json.dump(record, target)
    os.replace(target.name, support / "custom-state.json")


def read_record(path):
    try:
        if stat.S_ISREG(path.lstat().st_mode):
            value = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(value, dict):
                return value
    except (OSError, ValueError):
        pass
    return {}


def remove_empty(name, expected, parent=None):
    info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if identity(info) == expected:
        try:
            os.rmdir(name, dir_fd=parent)
        except OSError as error:
            if error.errno != errno.ENOTEMPTY:
                raise


def purge_custom(state, marker):
    record = read_record(marker)
    if not state.is_absolute() or record.get("path") != str(state):
        return
    # Bind checks and file removal to the same opened directory, even if renamed.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    root = os.open(state, flags)
    try:
        if identity(os.fstat(root)) != record.get("."):
            return
        for name, pattern in FILES.items():
            try:
                fd = os.open(name, flags, dir_fd=root)
            except OSError:
                continue
            try:
                if identity(os.fstat(fd)) != record.get(name):
                    continue
                for filename in os.listdir(fd):
                    if re.fullmatch(pattern, filename):
                        info = os.stat(filename, dir_fd=fd, follow_symlinks=False)
                        if stat.S_ISREG(info.st_mode):
                            os.unlink(filename, dir_fd=fd)
            finally:
                os.close(fd)
            if name != ".":
                remove_empty(name, record[name], root)
    finally:
        os.close(root)
    remove_empty(state, record["."])
    marker.unlink()


def purge(support, agent):
    try:
        with agent.open("rb") as source:
            installed = plistlib.load(source).get("EnvironmentVariables", {})
    except (OSError, ValueError, AttributeError, ExpatError):
        installed = {}

    def directory(key, default):
        return Path(os.environ.get(key) or installed.get(key) or default).expanduser()

    output = directory("RUNCAT_AI_USAGE_OUTPUT_DIR", Path.home() / "RunCatMetrics")
    state = directory("RUNCAT_AI_USAGE_STATE_DIR", support / "state")
    recorded = {} if state.is_symlink() else read_record(state / "profile-snapshots.json")
    for path in output.glob("claude-code-*.json"):
        if path.name in recorded and not path.is_symlink() and path.is_file():
            if hashlib.sha256(path.read_bytes()).hexdigest() == recorded[path.name]:
                path.unlink()
    for name in ("claude-code.json", "codex.json", "github-copilot.json"):
        (output / name).unlink(missing_ok=True)
    if state == support / "state" and not state.is_symlink():
        if state.is_dir():
            shutil.rmtree(state)
    elif state.is_symlink() or state.exists():
        try:
            purge_custom(state, support / "custom-state.json")
        except OSError as error:
            print(error, file=sys.stderr)
        if state.is_symlink() or state.exists():
            print(f"Kept custom or linked state directory: {state}", file=sys.stderr)
            print("Review history.db, telemetry.db, display.json, claude-accounts.json, "
                  "profile-snapshots.json, cache, statusline and collector-queue before manual removal.",
                  file=sys.stderr)


if __name__ == "__main__":
    action, support_root, path = sys.argv[1:]
    if action == "prepare":
        prepare(Path(path), Path(support_root))
    elif action == "purge":
        purge(Path(support_root), Path(path))
