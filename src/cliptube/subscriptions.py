# Copyright (C) 2026 ccdale
# Modified by ccdale on 2026-12-28.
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
from urllib.error import HTTPError, URLError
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
INACTIVE_AFTER_404S = 3
SEEN_RETENTION = timedelta(days=90)


class PollState(TypedDict):
    last_published: str
    seen_video_ids: dict[str, str]
    channel_cursors: dict[str, str]
    channel_cutoffs: dict[str, str]
    channel_names: dict[str, str]
    channel_404_counts: dict[str, int]
    inactive_channels: list[str]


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


def parse_feed(data: bytes) -> tuple[str | None, list[FeedEntry]]:
    root = ElementTree.fromstring(data)
    if root.tag != f"{{{NAMESPACES['atom']}}}feed":
        raise ValueError("Not an Atom feed")
    channel_name = root.findtext("atom:author/atom:name", namespaces=NAMESPACES)
    if not channel_name or not channel_name.strip():
        channel_name = root.findtext("atom:title", namespaces=NAMESPACES)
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
    return (
        channel_name.strip() if channel_name and channel_name.strip() else None
    ), entries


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
                "channel_cutoffs": {},
                "channel_names": {},
                "channel_404_counts": {},
                "inactive_channels": [],
            }
        state = json.loads(self.settings.state_file.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise TypeError("Invalid subscription state")
        last = state.get("last_published")
        seen = state.get("seen_video_ids")
        cursors = state.get("channel_cursors", {})
        cutoffs = state.get("channel_cutoffs")
        names = state.get("channel_names", {})
        counts = state.get("channel_404_counts", {})
        inactive = state.get("inactive_channels", [])
        if (
            not isinstance(last, str)
            or not isinstance(seen, dict)
            or not isinstance(cursors, dict)
            or ("channel_cutoffs" in state and not isinstance(cutoffs, dict))
            or not isinstance(names, dict)
            or not isinstance(counts, dict)
            or not isinstance(inactive, list)
        ):
            raise TypeError("Invalid subscription state")
        parse_timestamp(last)
        for records in (seen, cursors, cutoffs or {}):
            for key, value in records.items():
                if not isinstance(key, str) or not isinstance(value, str):
                    raise TypeError("Invalid subscription state entry")
                parse_timestamp(value)
        if cutoffs is not None and set(cutoffs) != set(cursors):
            raise TypeError("Subscription channel cutoffs do not match checkpoints")
        if cutoffs is None:
            # Legacy state has no original cutoff; allow matches at its checkpoint.
            cutoffs = {
                channel: (
                    max(
                        parse_timestamp(cursor),
                        datetime.min.replace(tzinfo=UTC) + timedelta(microseconds=1),
                    )
                    - timedelta(microseconds=1)
                ).isoformat()
                for channel, cursor in cursors.items()
            }
        if (
            any(
                not isinstance(k, str) or not isinstance(v, str)
                for k, v in names.items()
            )
            or any(
                not isinstance(k, str) or type(v) is not int or v < 1
                for k, v in counts.items()
            )
            or any(not isinstance(channel, str) for channel in inactive)
        ):
            raise TypeError("Invalid subscription channel state")
        return {
            "last_published": last,
            "seen_video_ids": seen,
            "channel_cursors": cursors,
            "channel_cutoffs": cutoffs,
            "channel_names": names,
            "channel_404_counts": counts,
            "inactive_channels": inactive,
        }

    def poll(self) -> None:
        state = self.load_state()
        try:
            channels = read_channels(self.settings.channels_file)
        except (OSError, ValueError) as exc:
            log.error("Cannot read subscription channels; will retry: %s", exc)
            return
        initial = state["last_published"]
        newest = parse_timestamp(initial)
        seen = state["seen_video_ids"]
        cursors = state["channel_cursors"]
        cutoffs = state["channel_cutoffs"]
        names = state["channel_names"]
        counts = state["channel_404_counts"]
        inactive = state["inactive_channels"]
        for channel in channels:
            cursors.setdefault(channel, initial)
            cutoffs.setdefault(channel, initial)
        retention_cutoff = datetime.now(UTC) - SEEN_RETENTION
        for channel in channels:
            if self.stop_event.is_set():
                break
            if channel in inactive:
                continue
            feed_url = "https://www.youtube.com/feeds/videos.xml?" + urlencode({
                "channel_id": channel
            })
            try:
                with urlopen(feed_url, timeout=10) as response:
                    data = response.read(2 * 1024 * 1024 + 1)
                    if len(data) > 2 * 1024 * 1024:
                        raise ValueError("Feed exceeds 2 MiB")
                    channel_name, entries = parse_feed(data)
            except HTTPError as exc:
                if exc.code == 404:
                    counts[channel] = counts.get(channel, 0) + 1
                    if counts[channel] >= INACTIVE_AFTER_404S:
                        inactive.append(channel)
                        counts.pop(channel)
                        log.warning(
                            "Subscription feed %s marked inactive after %s HTTP 404 responses",
                            channel,
                            INACTIVE_AFTER_404S,
                        )
                else:
                    counts.pop(channel, None)
                log.error("Subscription feed %s failed: %s", channel, exc)
                continue
            except (
                OSError,
                URLError,
                HTTPException,
                ElementTree.ParseError,
                ValueError,
                LookupError,
            ) as exc:
                counts.pop(channel, None)
                log.error("Subscription feed %s failed: %s", channel, exc)
                continue
            counts.pop(channel, None)
            if channel_name:
                names[channel] = channel_name
            elif entries:
                names[channel] = entries[0].channel
            since = parse_timestamp(cursors[channel])
            initial_cutoff = parse_timestamp(cutoffs[channel])
            channel_newest = since
            for entry in entries:
                if self.stop_event.is_set():
                    break
                channel_newest = max(channel_newest, entry.published)
                newest = max(newest, entry.published)
                if (
                    entry.published <= initial_cutoff
                    or (entry.published <= since and entry.published < retention_cutoff)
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
        state["seen_video_ids"] = {
            video_id: published
            for video_id, published in seen.items()
            if parse_timestamp(published) >= retention_cutoff
        }
        state["last_published"] = newest.isoformat()
        atomic_write_text(self.settings.state_file, json.dumps(state, indent=2) + "\n")

    def run(self) -> None:
        while not self.stop_event.is_set():
            self.poll()
            self.stop_event.wait(self.settings.poll_interval)
