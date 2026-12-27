# Copyright (C) 2026 ccdale
# Modified by ccdale on 2026-12-26.
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License, version 3 or later.
# This program is distributed WITHOUT ANY WARRANTY; see LICENSE for details.
"""Atomically publish YouTube jobs to the shared queue."""

import json
import os
import tempfile
import uuid
from pathlib import Path


def atomic_write_text(target: Path, text: str, *, mode: int = 0o600) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent, suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            os.fchmod(stream.fileno(), mode)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def write_queue_file(
    url: str, directory: str | Path, *, metadata: dict[str, str] | None = None
) -> Path:
    prefix = (
        "subscription-"
        if metadata and metadata.get("source") == "subscription"
        else "music-"
        if metadata and metadata.get("type") == "music"
        else ""
    )
    target = Path(directory) / f"{prefix}{uuid.uuid5(uuid.NAMESPACE_URL, url)}.txt"
    text = json.dumps({**metadata, "url": url}, ensure_ascii=False) if metadata else url
    atomic_write_text(target, text + "\n", mode=0o644)
    return target
