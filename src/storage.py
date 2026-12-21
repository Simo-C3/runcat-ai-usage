import json
import os
import plistlib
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


def support_directory(home: Path) -> Path:
    return home / "Library/Application Support/RunCat AI Usage"


def standard_state_directory(home: Path) -> Path:
    return support_directory(home) / "state"


def monitor_directory(home: Path, key: str, default: Path) -> Path:
    """Prefer explicit settings, then the live or retained monitor configuration."""
    if os.environ.get(key):
        return Path(os.environ[key]).expanduser()
    saved = support_directory(home) / "uninstalled-monitor.plist"
    for agent in (home / "Library/LaunchAgents/dev.runcat.ai-usage.plist", saved):
        if not configuration_exists(agent):
            continue
        if not stat.S_ISREG(agent.lstat().st_mode):
            raise ValueError(f"Expected a regular monitor configuration: {agent}")
        try:
            with agent.open("rb") as source:
                environment = plistlib.load(source)["EnvironmentVariables"]
            if key not in environment:
                # Installers before 0.5.0 never recorded these paths.
                return default
            value = environment[key]
            if not isinstance(value, str) or "\0" in value or not Path(value).is_absolute():
                raise ValueError("expected an absolute path")
        except (KeyError, TypeError, ValueError, ExpatError) as error:
            raise ValueError(f"Invalid {key} in {agent}. Set {key} explicitly.") from error
        directory = Path(value)
        if (agent == saved and key == "RUNCAT_AI_USAGE_STATE_DIR"
                and directory != default and not directory.is_dir()):
            raise ValueError(f"Saved state directory unavailable: {directory}. Set {key} explicitly.")
        return directory
    return default


def default_state_directory(home: Path) -> Path:
    return monitor_directory(home, "RUNCAT_AI_USAGE_STATE_DIR", standard_state_directory(home))


def default_output_directory(home: Path) -> Path:
    return monitor_directory(home, "RUNCAT_AI_USAGE_OUTPUT_DIR", home / "RunCatMetrics")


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
