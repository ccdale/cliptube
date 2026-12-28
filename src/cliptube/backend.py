# Copyright (C) 2026 ccdale
# Modified by ccdale on 2026-12-28.
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License, version 3 or later.
# This program is distributed WITHOUT ANY WARRANTY; see LICENSE for details.
"""Single-instance NAS queue consumer."""

import argparse
import configparser
import json
import logging
import os
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from math import isfinite
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen
from uuid import uuid4

from cliptube.history import checkUrl, task_type
from cliptube.music import (
    DEFAULT_BACKEND_MUSIC_OUTPUT,
    MusicSettings,
    is_music_metadata,
    music_arguments,
    music_settings,
)
from cliptube.shell import terminate_process_groups
from cliptube.subscriptions import SubscriptionPoller, SubscriptionSettings

log = logging.getLogger(__name__)

DEFAULT_SUBSCRIPTION_OUTPUT = (
    "/downloads/Subscriptions/%(upload_date>%Y-%m-%d)s/%(channel)s/%(title)s.%(ext)s"
)


@dataclass(frozen=True)
class BackendSettings:
    queue_dir: Path
    video_output: str
    playlist_output: str
    cookies: str
    ytdlp_config: str
    ytdlp: str
    poll_interval: float
    ntfy_url: str
    ntfy_topic: str
    download_archive: str = "/config/yt-dlp-archive.txt"
    subscription_output: str = DEFAULT_SUBSCRIPTION_OUTPUT
    music: MusicSettings = field(
        default_factory=lambda: MusicSettings(DEFAULT_BACKEND_MUSIC_OUTPUT, "opus")
    )
    classify_subscription_music: bool = False
    music_download_archive: str = "/config/yt-dlp-music-archive.txt"

    @classmethod
    def read(cls, path: Path) -> "BackendSettings":
        cfg = configparser.ConfigParser(interpolation=None)
        with path.open(encoding="utf-8") as stream:
            cfg.read_file(stream)
        return cls.from_config(cfg)

    @classmethod
    def from_config(cls, cfg: configparser.ConfigParser) -> "BackendSettings":
        section = cfg["backend"]
        interval = section.getfloat("poll_interval", fallback=5)
        if not isfinite(interval) or interval <= 0:
            raise ValueError("[backend] poll_interval must be finite and positive")
        ntfy_url = section.get("ntfy_url", "").strip().rstrip("/")
        ntfy_topic = section.get("ntfy_topic", "").strip()
        if bool(ntfy_url) != bool(ntfy_topic):
            raise ValueError("Both ntfy_url and ntfy_topic must be configured")
        if ntfy_url and not ntfy_url.startswith(("http://", "https://")):
            raise ValueError("[backend] ntfy_url must be an HTTP(S) URL")
        if ntfy_topic and ("/" in ntfy_topic or ntfy_topic in {".", ".."}):
            raise ValueError("[backend] ntfy_topic must be a single topic name")
        required = ("queue_dir", "video_output", "playlist_output")
        for key in required:
            if not section.get(key, "").strip():
                raise ValueError(f"[backend] {key} must not be empty")
        archive = section.get("download_archive", "/config/yt-dlp-archive.txt").strip()
        if not archive:
            raise ValueError("[backend] download_archive must not be empty")
        music_archive = section.get(
            "music_download_archive", "/config/yt-dlp-music-archive.txt"
        ).strip()
        if not music_archive:
            raise ValueError("[backend] music_download_archive must not be empty")
        subscription_output = section.get(
            "subscription_output", DEFAULT_SUBSCRIPTION_OUTPUT
        ).strip()
        if not subscription_output:
            raise ValueError("[backend] subscription_output must not be empty")
        return cls(
            Path(section["queue_dir"]).expanduser(),
            section["video_output"],
            section["playlist_output"],
            section.get("cookies", "").strip(),
            section.get("ytdlp_config", "").strip(),
            section.get("ytdlp", "yt-dlp").strip(),
            interval,
            ntfy_url,
            ntfy_topic,
            archive,
            subscription_output,
            music_settings(cfg, "backend", default_output=DEFAULT_BACKEND_MUSIC_OUTPUT),
            cfg.getboolean("subscriptions", "classify_music", fallback=False),
            music_archive,
        )


class Backend:
    def __init__(
        self,
        settings: BackendSettings,
        subscriptions: SubscriptionSettings | None = None,
    ):
        self.settings = settings
        self.subscriptions = subscriptions
        self.stopping = threading.Event()
        self.process: subprocess.Popen | None = None
        self.poller_error: Exception | None = None

    def stop(self, *_args):
        self.stopping.set()

    def notify(
        self,
        url: str,
        metadata: dict[str, str] | None = None,
        music: dict[str, Any] | None = None,
    ) -> None:
        if not self.settings.ntfy_url:
            return
        if music is not None or (metadata and metadata.get("source") == "subscription"):
            if music is not None:
                artist = (
                    music.get("artist") or music.get("uploader") or "Unknown artist"
                )
                title = music.get("track") or music.get("title") or "Unknown title"
                heading = f"Music Downloaded: {artist} - {title}"
                tags = ["musical_note"]
            else:
                heading = (
                    f"New Subscription: {metadata['channel']} - {metadata['title']}"
                )
                tags = ["video", "subscription"]
            data = json.dumps(
                {
                    "topic": self.settings.ntfy_topic,
                    "title": heading,
                    "message": f"Download finished: {url}",
                    "tags": tags,
                },
                ensure_ascii=False,
            ).encode("utf-8")
            request = Request(
                self.settings.ntfy_url + "/",
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
        else:
            request = Request(
                f"{self.settings.ntfy_url}/{quote(self.settings.ntfy_topic, safe='')}",
                data=f"Download finished: {url}".encode(),
                headers={"Title": "Cliptube download complete", "Tags": "video"},
                method="POST",
            )
        try:
            with urlopen(request, timeout=10) as response:
                response.read()
        except (OSError, URLError) as exc:
            log.error("Download completed but ntfy notification failed: %s", exc)

    def move(self, path: Path, folder: str) -> None:
        destination = path.parent / folder
        destination.mkdir(exist_ok=True)
        target = destination / path.name
        if target.exists():
            target = destination / f"{path.stem}-{uuid4().hex}.txt"
        os.replace(path, target)

    def probe_metadata(self, url: str) -> dict[str, Any]:
        command = [
            self.settings.ytdlp,
            "--ignore-config",
            "--dump-single-json",
            "--no-download",
            "--simulate",
            "--no-playlist",
            "--socket-timeout",
            "15",
        ]
        if self.settings.ytdlp_config:
            command.extend(["--config-locations", self.settings.ytdlp_config])
        if self.settings.cookies:
            command.extend(["--cookies", self.settings.cookies])
        command.append(url)
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        self.process = process
        deadline = time.monotonic() + 120
        completed = False
        try:
            while True:
                if self.stopping.is_set():
                    terminate_process_groups([process])
                    raise InterruptedError("Metadata probe interrupted")
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(command, 120)
                try:
                    stdout, stderr = process.communicate(timeout=0.25)
                    completed = True
                    break
                except subprocess.TimeoutExpired:
                    continue
            if process.returncode:
                raise subprocess.CalledProcessError(
                    process.returncode, command, output=stdout, stderr=stderr
                )
            result = json.loads(stdout)
            if not isinstance(result, dict):
                raise TypeError("Metadata probe returned a non-object JSON value")
            return result
        finally:
            if not completed:
                terminate_process_groups([process])
                process.wait()
            if process.stdout is not None:
                process.stdout.close()
            if process.stderr is not None:
                process.stderr.close()
            self.process = None

    def process_file(self, path: Path) -> None:
        try:
            text = path.read_text(encoding="utf-8").strip()
            metadata = None
            if text.startswith("{"):
                metadata = json.loads(text)
                if (
                    not isinstance(metadata, dict)
                    or metadata.get("source") not in (None, "subscription")
                    or metadata.get("type") not in (None, "music")
                    or (
                        metadata.get("source") is None
                        and metadata.get("type") != "music"
                    )
                    or not isinstance(metadata.get("url"), str)
                    or not metadata["url"].strip()
                    or (
                        metadata.get("source") == "subscription"
                        and any(
                            not isinstance(metadata.get(key), str)
                            or not metadata[key].strip()
                            for key in ("channel", "title")
                        )
                    )
                ):
                    raise ValueError("Invalid subscription queue metadata")
                text = metadata["url"]
            url = checkUrl(text)
            if not url or task_type(url) == "b" or "\n" in text or "\r" in text:
                raise ValueError("Queue file must contain one supported YouTube URL")
            parsed = urlparse(url)
            playlist = (
                parsed.hostname
                in {
                    "youtube.com",
                    "www.youtube.com",
                    "m.youtube.com",
                    "music.youtube.com",
                }
                and parsed.path == "/playlist"
            ) or (
                parsed.hostname == "music.youtube.com"
                and parsed.path.startswith("/browse/")
            )
            subscription = (
                metadata is not None and metadata.get("source") == "subscription"
            )
            is_music = task_type(url) == "music" or (
                metadata is not None and metadata.get("type") == "music"
            )
            if (
                not is_music
                and not playlist
                and (not subscription or self.settings.classify_subscription_music)
            ):
                is_music = is_music_metadata(self.probe_metadata(url))
            if self.stopping.is_set():
                log.info("Interrupted %s; retaining it for restart", path.name)
                return
            if is_music:
                output = self.settings.music.output
            elif subscription:
                output = self.settings.subscription_output
            elif playlist:
                output = self.settings.playlist_output
            else:
                output = self.settings.video_output
            cmd = [
                self.settings.ytdlp,
                "--ignore-config",
                "--download-archive",
                self.settings.music_download_archive
                if is_music
                else self.settings.download_archive,
                "--no-match-filters",
                "--match-filter",
                "!is_live & !is_upcoming",
            ]
            if is_music:
                cmd.extend(music_arguments(self.settings.music))
            else:
                cmd.extend(["--windows-filenames", "-o", output])
            if self.settings.ytdlp_config:
                cmd.extend(["--config-locations", self.settings.ytdlp_config])
            if self.settings.cookies:
                cmd.extend(["--cookies", self.settings.cookies])
            if not playlist:
                cmd.append("--no-playlist")
            with tempfile.TemporaryDirectory(prefix="cliptube-") as directory:
                marker = Path(directory) / "downloaded"
                template = (
                    "after_move:%(.{artist,uploader,track,title})j"
                    if is_music
                    else "after_move:%(id)s"
                )
                cmd.extend(["--print-to-file", template, str(marker)])
                cmd.append(url)
                log.info("Processing %s", path.name)
                self.process = subprocess.Popen(cmd, start_new_session=True)
                try:
                    while True:
                        if self.stopping.is_set():
                            terminate_process_groups([self.process])
                        try:
                            code = self.process.wait(timeout=0.25)
                            break
                        except subprocess.TimeoutExpired:
                            continue
                finally:
                    self.process = None
                result_lines = (
                    marker.read_text(encoding="utf-8").splitlines()
                    if marker.exists()
                    else []
                )
            if self.stopping.is_set():
                log.info("Interrupted %s; retaining it for restart", path.name)
                return
            if code:
                raise subprocess.CalledProcessError(code, cmd)
        except (
            OSError,
            UnicodeError,
            ValueError,
            TypeError,
            subprocess.CalledProcessError,
            subprocess.TimeoutExpired,
        ) as exc:
            if self.stopping.is_set():
                log.info("Interrupted %s; retaining it for restart", path.name)
                return
            log.error(
                "Failed to process %s: %s %s",
                path.name,
                exc,
                getattr(exc, "stderr", "") or "",
            )
            self.move(path, "error")
            return
        self.move(path, "completed")
        log.info("Completed %s", path.name)
        if is_music:
            for line in result_lines:
                try:
                    details = json.loads(line)
                    if not isinstance(details, dict):
                        raise TypeError("Music notification metadata must be an object")
                except (ValueError, TypeError) as exc:
                    log.error(
                        "Could not read music notification metadata from %s: %s",
                        path.name,
                        exc,
                    )
                    continue
                self.notify(url, metadata, details)
        elif result_lines:
            self.notify(url, metadata)

    def poll_subscriptions(self, settings: SubscriptionSettings) -> None:
        try:
            SubscriptionPoller(settings, self.settings.queue_dir, self.stopping).run()
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            log.exception("Subscription poller stopped")
            self.poller_error = exc
        finally:
            if not self.stopping.is_set() and self.poller_error is None:
                self.poller_error = RuntimeError(
                    "Subscription poller stopped unexpectedly"
                )
            self.stopping.set()

    def run(self) -> None:
        self.settings.queue_dir.mkdir(parents=True, exist_ok=True)
        thread = None
        if self.subscriptions and self.subscriptions.enabled:
            thread = threading.Thread(
                target=self.poll_subscriptions, args=(self.subscriptions,), daemon=True
            )
            thread.start()
        try:
            while not self.stopping.is_set():
                for path in sorted(self.settings.queue_dir.glob("*.txt")):
                    if self.stopping.is_set():
                        break
                    if path.is_file():
                        self.process_file(path)
                self.stopping.wait(self.settings.poll_interval)
        finally:
            self.stopping.set()
            if thread:
                thread.join(timeout=12)
                if thread.is_alive():
                    log.error("Subscription poller did not stop within 12 seconds")
        if self.poller_error is not None:
            raise RuntimeError("Subscription poller failed") from self.poller_error


def main() -> None:
    parser = argparse.ArgumentParser(description="Process NAS YouTube queue files")
    parser.add_argument("--config", type=Path, default=Path("/config/backend.cfg"))
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    cfg = configparser.ConfigParser(interpolation=None)
    with args.config.open(encoding="utf-8") as stream:
        cfg.read_file(stream)
    backend = Backend(BackendSettings.from_config(cfg), SubscriptionSettings.read(cfg))
    signal.signal(signal.SIGTERM, backend.stop)
    signal.signal(signal.SIGINT, backend.stop)
    backend.run()
