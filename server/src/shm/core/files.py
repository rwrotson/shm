# Durable file writes.

import json
import os
import uuid
from pathlib import Path


def atomic_write_json(path: Path, data: object) -> None:
    """Write `data` as JSON: fsync a temporary file, replace `path`, then fsync its directory.

    Raises OSError when the file system refuses a step.
    """
    text = json.dumps(data, indent=2)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with temporary.open("w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
