import hashlib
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


def atomic_write_json(path: Path, value: Dict[str, Any], *, expected_digest: Optional[str] = None) -> bytes:
    """Return the bytes written. A digest guards updates, an empty digest permits creation only."""
    data = (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_path = tempfile.mkstemp(prefix=".runcat-", dir=str(path.parent))
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(data)
        if expected_digest is None:
            os.replace(temporary_path, path)
        elif not path.exists():
            # Publish the complete first snapshot only if the name is still free.
            os.link(temporary_path, path)
            os.unlink(temporary_path)
        elif (expected_digest and not path.is_symlink() and path.is_file()
              and hashlib.sha256(path.read_bytes()).hexdigest() == expected_digest):
            os.replace(temporary_path, path)
        else:
            raise FileExistsError("unmanaged or edited snapshot")
        return data
    except Exception:
        try:
            os.unlink(temporary_path)
        except OSError:
            pass
        raise
