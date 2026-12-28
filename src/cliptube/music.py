# Copyright (C) 2026 ccdale
# Modified by ccdale on 2026-12-28.
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License, version 3 or later.
# This program is distributed WITHOUT ANY WARRANTY; see LICENSE for details.
"""Shared music configuration and metadata classification."""

import configparser
from dataclasses import dataclass
from typing import Any

MUSIC_OUTPUT_TEMPLATE = (
    "%(artist,uploader)s/%(album,playlist_title,title)s/"
    "%(track_number,playlist_index|)s%(track_number& - |)s%(title)s.%(ext)s"
)
DEFAULT_MUSIC_OUTPUT = f"/downloads/Music/{MUSIC_OUTPUT_TEMPLATE}"
DEFAULT_BACKEND_MUSIC_OUTPUT = f"/music/{MUSIC_OUTPUT_TEMPLATE}"


@dataclass(frozen=True)
class MusicSettings:
    output: str
    audio_format: str


def music_settings(
    cfg: configparser.ConfigParser,
    section: str,
    *,
    default_output: str = DEFAULT_MUSIC_OUTPUT,
) -> MusicSettings:
    output = cfg.get(section, "music_output", fallback=default_output, raw=True).strip()
    audio_format = cfg.get(section, "audio_format", fallback="opus").strip().lower()
    if not output:
        raise ValueError(f"[{section}] music_output must not be empty")
    if audio_format not in {"opus", "m4a", "mp3"}:
        raise ValueError(f"[{section}] audio_format must be opus, m4a or mp3")
    return MusicSettings(output, audio_format)


def music_arguments(settings: MusicSettings) -> list[str]:
    return [
        "-x",
        "--audio-format",
        settings.audio_format,
        "--audio-quality",
        "0",
        "--embed-thumbnail",
        "--embed-metadata",
        "--windows-filenames",
        "-o",
        settings.output,
    ]


def is_music_metadata(metadata: dict[str, Any]) -> bool:
    def populated(field: str) -> bool:
        value = metadata.get(field)
        return isinstance(value, str) and bool(value.strip())

    topic = any(
        isinstance(metadata.get(field), str)
        and metadata[field].strip().endswith(" - Topic")
        for field in ("channel", "uploader")
    )
    categories = metadata.get("categories")
    ratio = metadata.get("aspect_ratio")
    square_music = (
        isinstance(categories, list)
        and "Music" in categories
        and isinstance(ratio, (int, float))
        and not isinstance(ratio, bool)
        and ratio == 1.0
    )
    return topic or (populated("track") and populated("artist")) or square_music
