#
# Modified by ccdale on 2026-12-26.
#
# Copyright (c) 2023-2024, Chris Allison
#
#     This file is part of cliptube.
#
#     cliptube is free software: you can redistribute it and/or modify
#     it under the terms of the GNU General Public License as published by
#     the Free Software Foundation, either version 3 of the License, or
#     (at your option) any later version.
#
#     cliptube is distributed in the hope that it will be useful,
#     but WITHOUT ANY WARRANTY; without even the implied warranty of
#     MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#     GNU General Public License for more details.
#
#     You should have received a copy of the GNU General Public License
#     along with cliptube.  If not, see <http://www.gnu.org/licenses/>.
#

"""config module for cliptube application."""

import configparser
import os
import sys
from dataclasses import dataclass
from math import isfinite
from pathlib import Path

from cliptube import __appname__, errorRaise
from cliptube.pvr import DEFAULT_PVR_DIRECTORY

DEFAULT_YTDLP_BIN = "/home/chris/bin/yt-dlp"


@dataclass(frozen=True)
class ClipboardSettings:
    backend: str = "gnome"
    selection: str = "clipboard"
    sleeptime: float = 1.0
    historydays: int = 365


def getHistoryDays(cfg=None):
    """Return retention for completed history entries; zero prunes all completed entries."""
    if cfg is None:
        cfg = readConfig()
    try:
        days = cfg.getint("clipboard", "historydays", fallback=365)
    except ValueError as e:
        raise ValueError(
            "[clipboard] historydays must be a non-negative integer"
        ) from e
    if days < 0:
        raise ValueError("[clipboard] historydays must be a non-negative integer")
    return days


def getClipboardSettings(cfg=None):
    """Validate clipboard settings, preserving the legacy GNOME default."""
    if cfg is None:
        cfg = readConfig()
    backend = cfg.get("clipboard", "backend", fallback="gnome").strip().lower()
    selection = cfg.get("clipboard", "selection", fallback="clipboard").strip().lower()
    if backend not in {"gnome", "auto", "wayland", "x11", "poll"}:
        raise ValueError(
            "[clipboard] backend must be gnome, auto, wayland, x11 or poll"
        )
    if selection not in {"clipboard", "primary", "both"}:
        raise ValueError("[clipboard] selection must be clipboard, primary or both")
    return ClipboardSettings(
        backend, selection, getClipboardSleepTime(cfg), getHistoryDays(cfg)
    )


def getClipboardConfig(cfg=None):
    """Return clipboard settings (application-facing alias)."""
    return getClipboardSettings(cfg)


def getClipboardSleepTime(cfg=None, *, gnome=False):
    """Return a finite positive polling interval for the selected section."""
    if cfg is None:
        cfg = readConfig()
    section = "gnomeclipindicator" if gnome else "clipboard"
    try:
        interval = cfg.getfloat(section, "sleeptime", fallback=5.0 if gnome else 1.0)
    except ValueError as e:
        raise ValueError(
            f"[{section}] sleeptime must be a finite positive number"
        ) from e
    if not isfinite(interval) or interval <= 0:
        raise ValueError(f"[{section}] sleeptime must be a finite positive number")
    return interval


class ConfigFileNotFound(Exception):
    pass


def expandPath(path):
    return os.path.abspath(os.path.expanduser(path))


def readConfig(overrideappname=None):
    try:
        appname = __appname__ if overrideappname is None else overrideappname
        absfn = expandPath(f"~/.config/{appname}.cfg")
        cfgpath = Path(absfn)
        if not cfgpath.exists():
            raise ConfigFileNotFound(f"cannot find config file: {cfgpath}")
        config = configparser.ConfigParser()
        config.read(cfgpath)
        return config
    except (ConfigFileNotFound, OSError, configparser.Error) as e:
        errorRaise(sys.exc_info()[2], e)


def getYtDlpBin(cfg=None):
    try:
        if cfg is None:
            cfg = readConfig()
        return expandPath(cfg["mediaserver"].get("ytdlpbin") or DEFAULT_YTDLP_BIN)
    except (AttributeError, KeyError, OSError, TypeError) as e:
        errorRaise(sys.exc_info()[2], e)


def getYouTubeMode(cfg):
    mode = cfg.get("youtube", "mode", fallback="local").strip().lower()
    if mode not in {"local", "drop"}:
        raise ValueError("[youtube] mode must be local or drop")
    return mode


def getYouTubeQueueDirectory(cfg):
    path = cfg.get("youtube", "queue_dir", fallback="/mnt/nas/youtube/queue").strip()
    if not path:
        raise ValueError("[youtube] queue_dir must not be empty")
    return expandPath(path)


def getPlaylistOutput(cfg):
    return cfg.get(
        "youtube",
        "playlist_output",
        fallback="/mnt/nas/youtube/playlists/%(playlist_title)s/%(title)s.%(ext)s",
        raw=True,
    )


def getBBCHandlingEnabled(cfg=None):
    """Return whether BBC iPlayer and Sounds URLs should be queued."""
    if cfg is None:
        cfg = readConfig()
    try:
        return cfg.getboolean("bbc", "enabled", fallback=True)
    except ValueError as e:
        raise ValueError("[bbc] enabled must be a valid boolean value") from e


def getBBCPvrDirectory(cfg=None):
    """Return the configured PVR directory or its built-in default."""
    if cfg is None:
        cfg = readConfig()
    path = cfg.get("bbc", "pvrdir", fallback=DEFAULT_PVR_DIRECTORY)
    return expandPath(path or DEFAULT_PVR_DIRECTORY)


def writeConfig(cfg):
    try:
        absfn = expandPath(f"~/.config/{__appname__}.cfg")
        with open(absfn, "w") as ofn:
            cfg.write(ofn)
    except OSError as e:
        errorRaise(sys.exc_info()[2], e)
