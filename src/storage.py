import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional


def read_object(path: Path) -> Optional[Dict[str, Any]]:
    try:
        with path.open(encoding="utf-8") as source:
            value = json.load(source)
        return value if isinstance(value, dict) else None
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError):
        return None


def atomic_write_json(path: Path, value: Dict[str, Any]) -> bytes:
    """Return the exact bytes written so callers can identify generated snapshots."""
    data = (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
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
