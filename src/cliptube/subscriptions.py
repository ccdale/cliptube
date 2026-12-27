# Copyright (C) 2026 ccdale
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License, version 3 or later.
# This program is distributed WITHOUT ANY WARRANTY; see LICENSE for details.
"""Poll YouTube channel feeds and persist subscription checkpoints."""

import configparser
import json
import logging
import re
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http.client import HTTPException
from math import isfinite
from pathlib import Path
from typing import TypedDict
from urllib.error import URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import urlopen
from xml.etree import ElementTree

from cliptube.dropqueue import atomic_write_text, write_queue_file
from cliptube.history import checkUrl

log = logging.getLogger(__name__)
NAMESPACES = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
}
CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]+")
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]+")


class PollState(TypedDict):
    last_published: str
    seen_video_ids: dict[str, str]
    channel_cursors: dict[str, str]


def parse_timestamp(value: str) -> datetime:
    timestamp = datetime.fromisoformat(value)
    if timestamp.tzinfo is None or timestamp.utcoffset() != timedelta(0):
        raise ValueError(f"Expected a UTC timestamp: {value}")
    return timestamp.astimezone(UTC)


@dataclass(frozen=True)
class SubscriptionSettings:
    enabled: bool
    channels_file: Path
    state_file: Path
    initial_since: str
    poll_interval: float
    skip_shorts: bool

    @classmethod
    def read(cls, cfg: configparser.ConfigParser) -> "SubscriptionSettings":
        enabled = cfg.getboolean("subscriptions", "enabled", fallback=False)
        interval = cfg.getfloat("subscriptions", "poll_interval_seconds", fallback=1800)
        if not isfinite(interval) or interval <= 0:
            raise ValueError(
                "[subscriptions] poll_interval_seconds must be finite and positive"
            )
        channels = cfg.get(
            "subscriptions", "channels_file", fallback="/config/subscriptions.txt"
        ).strip()
        state = cfg.get(
            "subscriptions", "state_file", fallback="/config/subscriptions_state.json"
        ).strip()
        if not channels or not state:
            raise ValueError(
                "[subscriptions] channels_file and state_file must not be empty"
            )
        return cls(
            enabled,
            Path(channels).expanduser(),
            Path(state).expanduser(),
            cfg.get(
                "subscriptions", "initial_since", fallback="2026-12-26T10:00:00Z"
            ).strip(),
            interval,
            cfg.getboolean("subscriptions", "skip_shorts", fallback=True),
        )


@dataclass(frozen=True)
class FeedEntry:
    video_id: str
    title: str
    channel: str
    published: datetime
    url: str


def read_channels(path: Path) -> list[str]:
    channels = []
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), 1
    ):
        channel = line.split("#", 1)[0].strip()
        if not channel:
            continue
        if not CHANNEL_ID.fullmatch(channel):
            raise ValueError(f"Invalid channel ID at {path}:{line_number}: {channel}")
        if channel not in channels:
            channels.append(channel)
    return channels


def required_text(item: ElementTree.Element, path: str) -> str:
    text = item.findtext(path, namespaces=NAMESPACES)
    if text is None or not text.strip():
        raise ValueError(f"Missing feed field {path}")
    return text.strip()


def parse_feed(data: bytes) -> list[FeedEntry]:
    root = ElementTree.fromstring(data)
    if root.tag != f"{{{NAMESPACES['atom']}}}feed":
        raise ValueError("Not an Atom feed")
    entries = []
    for item in root.findall("atom:entry", NAMESPACES):
        video_id = required_text(item, "yt:videoId")
        link = item.find("atom:link[@rel='alternate']", NAMESPACES)
        url = link.get("href", "").strip() if link is not None else ""
        parsed = urlparse(url)
        if parsed.hostname == "youtu.be":
            link_id = parsed.path.strip("/")
        elif parsed.path.startswith("/shorts/"):
            link_id = parsed.path.removeprefix("/shorts/").strip("/")
        else:
            link_id = parse_qs(parsed.query).get("v", [""])[0]
        if (
            not VIDEO_ID.fullmatch(video_id)
            or not checkUrl(url)
            or parsed.hostname
            not in {"youtu.be", "youtube.com", "www.youtube.com", "m.youtube.com"}
            or link_id != video_id
        ):
            raise ValueError("Invalid video ID or alternate YouTube URL")
        entries.append(
            FeedEntry(
                video_id,
                required_text(item, "atom:title"),
                required_text(item, "atom:author/atom:name"),
                parse_timestamp(required_text(item, "atom:published")),
                url,
            )
        )
    return entries


class SubscriptionPoller:
    def __init__(
        self,
        settings: SubscriptionSettings,
        queue_dir: Path,
        stop_event: threading.Event | None = None,
    ):
        self.settings = settings
        self.queue_dir = queue_dir
        self.stop_event = stop_event if stop_event is not None else threading.Event()

    def load_state(self) -> PollState:
        if not self.settings.state_file.exists():
            return {
                "last_published": parse_timestamp(
                    self.settings.initial_since
                ).isoformat(),
                "seen_video_ids": {},
                "channel_cursors": {},
            }
        state = json.loads(self.settings.state_file.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise TypeError("Invalid subscription state")
        last = state.get("last_published")
        seen = state.get("seen_video_ids")
        cursors = state.get("channel_cursors", {})
        if (
            not isinstance(last, str)
            or not isinstance(seen, dict)
            or not isinstance(cursors, dict)
        ):
            raise TypeError("Invalid subscription state")
        parse_timestamp(last)
        for records in (seen, cursors):
            for key, value in records.items():
                if not isinstance(key, str) or not isinstance(value, str):
                    raise TypeError("Invalid subscription state entry")
                parse_timestamp(value)
        return {
            "last_published": last,
            "seen_video_ids": seen,
            "channel_cursors": cursors,
        }

    def poll(self) -> None:
        state = self.load_state()
        channels = read_channels(self.settings.channels_file)
        initial = state["last_published"]
        newest = parse_timestamp(initial)
        seen = state["seen_video_ids"]
        cursors = state["channel_cursors"]
        for channel in channels:
            cursors.setdefault(channel, initial)
        for channel in channels:
            if self.stop_event.is_set():
                break
            feed_url = "https://www.youtube.com/feeds/videos.xml?" + urlencode({
                "channel_id": channel
            })
            try:
                with urlopen(feed_url, timeout=10) as response:
                    data = response.read(2 * 1024 * 1024 + 1)
                    if len(data) > 2 * 1024 * 1024:
                        raise ValueError("Feed exceeds 2 MiB")
                    entries = parse_feed(data)
            except (
                OSError,
                URLError,
                HTTPException,
                ElementTree.ParseError,
                ValueError,
                LookupError,
            ) as exc:
                log.error("Subscription feed %s failed: %s", channel, exc)
                continue
            since = parse_timestamp(cursors[channel])
            channel_newest = since
            for entry in entries:
                if self.stop_event.is_set():
                    break
                channel_newest = max(channel_newest, entry.published)
                newest = max(newest, entry.published)
                if (
                    entry.published <= since
                    or entry.video_id in seen
                    or (self.settings.skip_shorts and "/shorts/" in entry.url)
                ):
                    continue
                write_queue_file(
                    entry.url,
                    self.queue_dir,
                    metadata={
                        "source": "subscription",
                        "channel": entry.channel,
                        "title": entry.title,
                    },
                )
                seen[entry.video_id] = entry.published.isoformat()
                log.info(
                    "Queued subscription video %s from %s", entry.video_id, channel
                )
            else:
                cursors[channel] = channel_newest.isoformat()
        cutoff = datetime.now(UTC) - timedelta(days=90)
        state["seen_video_ids"] = {
            video_id: published
            for video_id, published in seen.items()
            if parse_timestamp(published) >= cutoff
        }
        state["last_published"] = newest.isoformat()
        atomic_write_text(self.settings.state_file, json.dumps(state, indent=2) + "\n")

    def run(self) -> None:
        while not self.stop_event.is_set():
            self.poll()
            self.stop_event.wait(self.settings.poll_interval)
