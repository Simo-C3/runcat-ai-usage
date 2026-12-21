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

# The installer runs Python in isolated mode.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from storage import default_output_directory, default_state_directory, open_directory, snapshot_manifest


# Only these names are reserved inside a new, installer-created state directory.
FILES = {
    ".": r"(?:history|telemetry)\.db(?:-wal|-shm|-journal)?|(?:display|claude-accounts|profile-snapshots(?:-[0-9a-f]{64})?)\.json",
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


def purge_snapshots(output, state):
    try:
        root = open_directory(output)
    except FileNotFoundError:
        return
    except OSError as error:
        print(f"Kept output directory {output}: {error}", file=sys.stderr)
        return
    try:
        recorded = read_record(state / "profile-snapshots.json")
        recorded.update(read_record(snapshot_manifest(state, output)))
        for name in os.listdir(root):
            if not re.fullmatch(r"(?:codex|github-copilot|claude-code(?:-[a-z0-9][a-z0-9_-]{0,47})?)\.json", name):
                continue
            try:
                info = os.stat(name, dir_fd=root, follow_symlinks=False)
                expected = recorded.get(name)
                if not expected or not stat.S_ISREG(info.st_mode):
                    print(f"Kept unverified snapshot: {output / name}", file=sys.stderr)
                    continue
                with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=root), "rb") as source:
                    digest = hashlib.sha256(source.read()).hexdigest()
                if digest == expected:
                    os.unlink(name, dir_fd=root)
                else:
                    print(f"Kept edited snapshot: {output / name}", file=sys.stderr)
            except OSError as error:
                print(f"Kept snapshot: {error}", file=sys.stderr)
    finally:
        os.close(root)


def purge(support, agent):
    try:
        installed = {}
        if stat.S_ISREG(agent.lstat().st_mode):
            with agent.open("rb") as source:
                installed = plistlib.load(source).get("EnvironmentVariables", {})
    except (OSError, ValueError, AttributeError, ExpatError):
        installed = {}

    def directory(key):
        value = os.environ.get(key) or (installed.get(key) if isinstance(installed, dict) else None)
        return Path(value) if isinstance(value, str) and "\0" not in value and Path(value).is_absolute() else None

    # Missing installation metadata is not evidence of a default installation.
    state = directory("RUNCAT_AI_USAGE_STATE_DIR")
    if state is None:
        print("Skipped state and snapshots: no verified state path.", file=sys.stderr)
        return
    output = directory("RUNCAT_AI_USAGE_OUTPUT_DIR")
    if output is not None and not state.is_symlink():
        purge_snapshots(output, state)
    else:
        print("Skipped snapshots: no verified state or output path.", file=sys.stderr)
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
                  "profile-snapshots*.json, cache, statusline and collector-queue before manual removal.",
                  file=sys.stderr)


if __name__ == "__main__":
    if sys.argv[1] == "directory":
        resolve = {"state": default_state_directory, "output": default_output_directory}[sys.argv[2]]
        try:
            directory = resolve(Path(sys.argv[3]))
            if not directory.is_absolute() or "\n" in str(directory):
                sys.exit("Choose an absolute directory without newlines.")
            print(directory)
        except (OSError, ValueError, RuntimeError) as error:
            sys.exit(str(error))
        sys.exit(0)

    action, support_root, path = sys.argv[1:4]
    if action == "prepare":
        try:
            os.close(open_directory(Path(sys.argv[4]), create=True))
        except OSError as error:
            sys.exit(f"Choose a writable output directory without symlinks: {sys.argv[4]} ({error})")
        prepare(Path(path), Path(support_root))
    elif action == "purge":
        purge(Path(support_root), Path(path))
