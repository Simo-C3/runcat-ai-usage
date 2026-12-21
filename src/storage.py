import errno
import hashlib
import json
import os
import plistlib
import secrets
import stat
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional
from xml.parsers.expat import ExpatError


def configuration_exists(path: Path) -> bool:
    """Only genuine absence permits defaults. Propagate inaccessible or dangling paths."""
    for entry in (path, *path.parents):
        try:
            info = entry.lstat()
        except FileNotFoundError:
            continue
        # The nearest existing entry may be a link whose target disappeared.
        if stat.S_ISLNK(info.st_mode):
            entry.stat()
        return entry == path
    return False


def monitor_directory(home: Path, key: str, default: Path) -> Path:
    """Prefer explicit settings, then the live or retained monitor configuration."""
    if os.environ.get(key):
        return Path(os.environ[key]).expanduser()
    saved = home / "Library/Application Support/RunCat AI Usage/uninstalled-monitor.plist"
    for agent in (home / "Library/LaunchAgents/dev.runcat.ai-usage.plist", saved):
        if not configuration_exists(agent):
            continue
        if not stat.S_ISREG(agent.lstat().st_mode):
            raise ValueError(f"Expected a regular monitor configuration: {agent}")
        try:
            with agent.open("rb") as source:
                value = plistlib.load(source)["EnvironmentVariables"][key]
            if not isinstance(value, str) or "\0" in value or not Path(value).is_absolute():
                raise ValueError("expected an absolute path")
        except (KeyError, TypeError, ValueError, ExpatError) as error:
            raise ValueError(f"Invalid {key} in {agent}. Set {key} explicitly.") from error
        directory = Path(value)
        if agent == saved and key == "RUNCAT_AI_USAGE_STATE_DIR" and not directory.is_dir():
            raise ValueError(f"Saved state directory unavailable: {directory}. Set {key} explicitly.")
        return directory
    return default


def default_state_directory(home: Path) -> Path:
    return monitor_directory(home, "RUNCAT_AI_USAGE_STATE_DIR", home / "Library/Application Support/RunCat AI Usage/state")


def default_output_directory(home: Path) -> Path:
    return monitor_directory(home, "RUNCAT_AI_USAGE_OUTPUT_DIR", home / "RunCatMetrics")


def snapshot_manifest(state: Path, output: Path) -> Path:
    """Keep writers for different destinations independent without storing absolute paths."""
    key = hashlib.sha256(os.fsencode(output.resolve())).hexdigest()
    return state / f"profile-snapshots-{key}.json"


def read_object(path: Path) -> Optional[Dict[str, Any]]:
    try:
        with path.open(encoding="utf-8") as source:
            value = json.load(source)
        return value if isinstance(value, dict) else None
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError):
        return None


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def atomic_write_json(path: Path, value: Dict[str, Any]) -> bytes:
    data = json_bytes(value)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_path = tempfile.mkstemp(prefix=".runcat-", dir=str(path.parent))
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(data)
        os.replace(temporary_path, path)
        return data
    except Exception:
        try:
            os.unlink(temporary_path)
        except OSError:
            pass
        raise


def open_directory(path: Path, *, create=False) -> int:
    """Open each component without following links. The caller closes the result."""
    root, *parts = path.absolute().parts
    # macOS exposes these system directories through aliases under /.
    if len(parts) > 1 and parts[0] in ("tmp", "var", "etc"):
        root = os.path.join(root, parts.pop(0))
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts:
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass  # A concurrent creator still has to pass O_NOFOLLOW.
                child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


class SnapshotSkipped(Exception):
    """A single snapshot cannot be published safely."""


def write_snapshot(directory, name, value, expected_digest):
    """Keep checks, temporary file and publication in the same opened directory."""
    try:
        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        info = None
    except PermissionError as error:
        if expected_digest is None:
            raise
        raise SnapshotSkipped(f"cannot inspect snapshot: {error}") from error
    if info is not None:
        if not stat.S_ISREG(info.st_mode):
            raise SnapshotSkipped("not a regular snapshot")
        if expected_digest is not None:
            if not expected_digest:
                raise SnapshotSkipped("unmanaged snapshot")
            try:
                with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory), "rb") as source:
                    digest = hashlib.sha256(source.read()).hexdigest()
            except OSError as error:
                raise SnapshotSkipped(f"cannot verify snapshot: {error}") from error
            if digest != expected_digest:
                raise SnapshotSkipped("edited snapshot")

    data = json_bytes(value)
    temporary = ".runcat-" + secrets.token_hex(12)
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
        if info is None and expected_digest is not None:
            # Only additional profiles require exclusive publication.
            try:
                os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
            except OSError as error:
                if error.errno not in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM):
                    raise
                raise SnapshotSkipped("cannot safely create snapshot without hard links") from error
        else:
            os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
            temporary = None
    finally:
        if temporary is not None:
            os.unlink(temporary, dir_fd=directory)
    return data
