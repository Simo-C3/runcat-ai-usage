"""Resolve and purge local state for the installer and uninstaller."""

import os
from pathlib import Path
import re
import shutil
import sys

# The installer runs Python in isolated mode.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from storage import default_output_directory, default_state_directory, standard_state_directory

SNAPSHOT = re.compile(r"(?:codex|github-copilot|claude-code(?:-[a-z0-9][a-z0-9_-]{0,47})?)\.json")


def resolve(function, home, fallback):
    """The same resolution as the CLI; unusable settings fall back to the default location."""
    try:
        directory = function(home)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Using {fallback}: {error}", file=sys.stderr)
        return fallback
    return directory if directory.is_absolute() else fallback


def purge_snapshots(output):
    """The output directory belongs to the monitor: remove its snapshot files by name."""
    try:
        names = os.listdir(output)
    except FileNotFoundError:
        return
    for name in names:
        path = output / name
        if SNAPSHOT.fullmatch(name) and path.is_file() and not path.is_symlink():
            path.unlink()


def purge(home):
    default = standard_state_directory(home)
    state = resolve(default_state_directory, home, default)
    purge_snapshots(resolve(default_output_directory, home, home / "RunCatMetrics"))
    if state == default and not state.is_symlink():
        if state.is_dir():
            shutil.rmtree(state)
    elif state.is_symlink() or state.exists():
        # A custom directory may hold other data: leave its removal to the user.
        print(f"Kept custom state directory: {state}", file=sys.stderr)


if __name__ == "__main__":
    # state.py purge HOME | state.py directory {state,output} HOME
    if sys.argv[1] == "purge":
        purge(Path(sys.argv[2]))
    else:
        function = {"state": default_state_directory, "output": default_output_directory}[sys.argv[2]]
        try:
            directory = function(Path(sys.argv[3]))
        except (OSError, ValueError, RuntimeError) as error:
            sys.exit(str(error))
        if not directory.is_absolute() or "\n" in str(directory):
            sys.exit("Choose an absolute directory without newlines.")
        print(directory)
