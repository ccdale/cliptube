# Copyright (C) 2026 ccdale
# Modified by ccdale on 2026-12-28.
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License, version 3 or later.
# This program is distributed WITHOUT ANY WARRANTY; see LICENSE for details.
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import pytest

from cliptube.backend import DEFAULT_SUBSCRIPTION_OUTPUT, Backend, BackendSettings
from cliptube.dropqueue import write_queue_file
from cliptube.music import is_music_metadata

ORIGINAL_PROBE = Backend.probe_metadata


@pytest.fixture(autouse=True)
def default_probe(monkeypatch):
    monkeypatch.setattr(Backend, "probe_metadata", lambda self, url: {})


@pytest.fixture
def settings(tmp_path):
    return BackendSettings(
        tmp_path / "queue",
        "/media/videos/%(title)s.%(ext)s",
        "/media/playlists/%(playlist_title)s/%(title)s.%(ext)s",
        "",
        "",
        "yt-dlp",
        1,
        "",
        "",
    )


def test_entrypoint_preserves_home_when_gosu_resets_it(tmp_path):
    gosu = tmp_path / "gosu"
    gosu.write_text('#!/bin/sh\nshift\nHOME=/ exec "$@"\n')
    gosu.chmod(0o755)
    entrypoint = Path(__file__).resolve().parents[1] / "scripts/backend-entrypoint.sh"
    result = subprocess.run(
        ["sh", str(entrypoint), "sh", "-c", 'printf %s "$HOME"'],
        env={
            **os.environ,
            "HOME": "/config",
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout == "/config"


@pytest.mark.parametrize(
    ("url", "output", "video"),
    [
        ("https://youtu.be/abc", "/media/videos/%(title)s.%(ext)s", True),
        ("https://youtu.be/playlist123", "/media/videos/%(title)s.%(ext)s", True),
        (
            "https://youtube.com/playlist?list=abc",
            "/media/playlists/%(playlist_title)s/%(title)s.%(ext)s",
            False,
        ),
    ],
)
def test_download_archives_and_selects_output(settings, url, output, video):
    path = write_queue_file(url, settings.queue_dir)
    backend = Backend(settings)
    with patch("cliptube.backend.subprocess.Popen") as popen:
        popen.return_value.wait.return_value = 0
        backend.process_file(path)
    cmd = popen.call_args.args[0]
    assert cmd[cmd.index("-o") + 1] == output
    assert "--windows-filenames" in cmd
    assert cmd[cmd.index("--download-archive") + 1] == "/config/yt-dlp-archive.txt"
    assert cmd[cmd.index("--match-filter") + 1] == "!is_live & !is_upcoming"
    assert ("--no-playlist" in cmd) is video
    assert (settings.queue_dir / "completed" / path.name).read_text() == url + "\n"
    assert not path.exists()


def test_subscription_job_uses_configured_output(settings):
    from dataclasses import replace

    template = (
        "/media/subscriptions/%(upload_date>%Y-%m-%d)s/%(channel)s/%(title)s.%(ext)s"
    )
    settings = replace(settings, subscription_output=template)
    path = write_queue_file(
        "https://youtu.be/abc",
        settings.queue_dir,
        metadata={"source": "subscription", "channel": "Channel", "title": "Title"},
    )
    with patch("cliptube.backend.subprocess.Popen") as popen:
        popen.return_value.wait.return_value = 0
        Backend(settings).process_file(path)
    cmd = popen.call_args.args[0]
    assert cmd[cmd.index("-o") + 1] == template
    assert "--windows-filenames" in cmd


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ({"channel": "Example - Topic"}, True),
        ({"uploader": "Artist - Topic"}, True),
        ({"track": "Song", "artist": "Artist"}, True),
        ({"categories": ["Music"], "aspect_ratio": 1.0}, True),
        ({"categories": ["Music"], "aspect_ratio": 16 / 9}, False),
        ({"track": "Song", "artist": "  "}, False),
    ],
)
def test_music_metadata_classifier(metadata, expected):
    assert is_music_metadata(metadata) is expected


@pytest.mark.parametrize(
    ("video_id", "title", "channel", "duration", "aspect_ratio"),
    [
        pytest.param(
            "n61ULEU7CO0",
            "Best of lofi hip hop 2021 ✨ [beats to relax/study to]",
            "Lofi Girl",
            22258,
            1.78,
            id="lofi-2021",
        ),
        pytest.param(
            "i43tkaTXtwI",
            "Best of lofi hip hop 2022 🎆 - beats to relax/study to",
            "Lofi Girl",
            11474,
            1.78,
            id="lofi-2022",
        ),
        pytest.param(
            "17lotd0HYCw",
            "Interstellar Ambience | Dark Ambient Music for Deep Focus & Relaxation (8 Hours)",
            "Allan Ariza",
            28830,
            1.78,
            id="dark-ambient",
        ),
        pytest.param(
            "o5TaRyiqgzc",
            "The Only Music That Lets You Sleep [No Ads] — Dark Neoclassical Cello",
            "Nocturne Cello",
            7166,
            1.78,
            id="neoclassical-cello",
        ),
        pytest.param(
            "R1UG5AsHcN0",
            "Relaxing Electric Guitar [1 hour, no repeats] | Instrumental Music for Stress Relief or Deep Focus",
            "Sky Valley Records",
            4017,
            1.78,
            id="electric-guitar",
        ),
        pytest.param(
            "L3joz294TVw",
            "Focus & Flow | Slow Instrumental Calming Vibes for Study, Writing & Deep Work (No Vocals)",
            "Offshore. 歐非雪",
            7903,
            1.5,
            id="instrumental-focus",
        ),
        pytest.param(
            "JElyhCKzhWI",
            "vintage jazz on a rainy 1940s night | cozy ambience to relax",
            "Lepreezy",
            11398,
            1.78,
            id="jazz-rain-overlay",
        ),
    ],
)
def test_verified_music_mix_metadata_preserves_video_routing(
    settings,
    video_id,
    title,
    channel,
    duration,
    aspect_ratio,
):
    # Relevant fields captured with yt-dlp on 2026-12-27; tests never contact YouTube.
    metadata = {
        "id": video_id,
        "title": title,
        "channel": channel,
        "uploader": channel,
        "duration": duration,
        "track": None,
        "artist": None,
        "categories": ["Music"],
        "aspect_ratio": aspect_ratio,
        "is_live": False,
        "live_status": "not_live",
    }
    assert is_music_metadata(metadata) is False
    url = f"https://www.youtube.com/watch?v={video_id}"
    path = write_queue_file(url, settings.queue_dir)
    with (
        patch.object(Backend, "probe_metadata", return_value=metadata) as probe,
        patch("cliptube.backend.subprocess.Popen") as popen,
    ):
        popen.return_value.wait.return_value = 0
        Backend(settings).process_file(path)
    probe.assert_called_once_with(url)
    command = popen.call_args.args[0]
    assert command[command.index("-o") + 1] == settings.video_output
    assert "-x" not in command
    assert command[command.index("--download-archive") + 1] == settings.download_archive
    assert (settings.queue_dir / "completed" / path.name).exists()


def test_detected_topic_video_uses_music_extraction(settings):
    url = "https://www.youtube.com/watch?v=abc"
    path = write_queue_file(url, settings.queue_dir)
    with (
        patch.object(
            Backend, "probe_metadata", return_value={"channel": "Artist - Topic"}
        ) as probe,
        patch("cliptube.backend.subprocess.Popen") as popen,
    ):
        popen.return_value.wait.return_value = 0
        Backend(settings).process_file(path)
    probe.assert_called_once_with(url)
    cmd = popen.call_args.args[0]
    assert {
        "-x",
        "--embed-thumbnail",
        "--embed-metadata",
        "--windows-filenames",
    } <= set(cmd)
    assert cmd[cmd.index("--audio-format") + 1] == "opus"
    assert cmd[cmd.index("--audio-quality") + 1] == "0"
    assert cmd[cmd.index("-o") + 1] == settings.music.output
    assert (
        cmd[cmd.index("--download-archive") + 1] == "/config/yt-dlp-music-archive.txt"
    )


def test_music_job_notifies_with_actual_track_metadata(settings):
    from dataclasses import replace
    from pathlib import Path

    settings = replace(settings, ntfy_url="https://ntfy.example", ntfy_topic="media")
    path = write_queue_file(
        "https://music.youtube.com/watch?v=abc",
        settings.queue_dir,
        metadata={"type": "music"},
    )

    def spawn(cmd, **kwargs):
        assert (
            cmd[cmd.index("--print-to-file") + 1]
            == "after_move:%(.{artist,uploader,track,title})j"
        )
        Path(cmd[cmd.index("--print-to-file") + 2]).write_text(
            json.dumps({"artist": "Björk", "track": "Song", "title": "Video title"})
            + "\n"
        )
        process = Mock()
        process.wait.return_value = 0
        return process

    with (
        patch.object(
            Backend, "probe_metadata", side_effect=AssertionError("unexpected probe")
        ),
        patch("cliptube.backend.subprocess.Popen", side_effect=spawn),
        patch("cliptube.backend.urlopen") as post,
    ):
        Backend(settings).process_file(path)
    assert (
        json.loads(post.call_args.args[0].data)["title"]
        == "Music Downloaded: Björk - Song"
    )


def test_subscription_and_playlist_are_not_probed_by_default(settings):
    jobs = [
        write_queue_file("https://youtube.com/playlist?list=abc", settings.queue_dir),
        write_queue_file(
            "https://youtu.be/sub",
            settings.queue_dir,
            metadata={"source": "subscription", "channel": "Artist", "title": "Song"},
        ),
    ]
    with (
        patch.object(
            Backend, "probe_metadata", side_effect=AssertionError("unexpected probe")
        ),
        patch("cliptube.backend.subprocess.Popen") as popen,
    ):
        popen.return_value.wait.return_value = 0
        for path in jobs:
            Backend(settings).process_file(path)
    assert popen.call_count == 2
    assert "-x" not in popen.call_args.args[0]


def test_subscription_music_classification_can_be_enabled(settings):
    from dataclasses import replace

    settings = replace(settings, classify_subscription_music=True)
    path = write_queue_file(
        "https://youtu.be/sub",
        settings.queue_dir,
        metadata={"source": "subscription", "channel": "Artist", "title": "Song"},
    )
    with (
        patch.object(
            Backend, "probe_metadata", return_value={"channel": "Artist - Topic"}
        ) as probe,
        patch("cliptube.backend.subprocess.Popen") as popen,
    ):
        popen.return_value.wait.return_value = 0
        Backend(settings).process_file(path)
    probe.assert_called_once()
    assert "-x" in popen.call_args.args[0]


def test_explicitly_tagged_subscription_music_bypasses_probe(settings):
    path = write_queue_file(
        "https://youtu.be/sub",
        settings.queue_dir,
        metadata={
            "source": "subscription",
            "channel": "Artist",
            "title": "Song",
            "type": "music",
        },
    )
    with (
        patch.object(
            Backend, "probe_metadata", side_effect=AssertionError("unexpected probe")
        ),
        patch("cliptube.backend.subprocess.Popen") as popen,
    ):
        popen.return_value.wait.return_value = 0
        Backend(settings).process_file(path)
    assert "-x" in popen.call_args.args[0]


def test_probe_failure_moves_job_to_error_without_downloading(settings):
    path = write_queue_file("https://youtu.be/fail", settings.queue_dir)
    with (
        patch.object(
            Backend, "probe_metadata", side_effect=ValueError("invalid metadata")
        ),
        patch("cliptube.backend.subprocess.Popen") as popen,
    ):
        Backend(settings).process_file(path)
    popen.assert_not_called()
    assert (settings.queue_dir / "error" / path.name).exists()


def test_metadata_probe_executes_yt_dlp_and_parses_json(settings, tmp_path):
    from dataclasses import replace

    executable = tmp_path / "fake-yt-dlp"
    arguments = tmp_path / "arguments"
    executable.write_text(
        "#!/usr/bin/env python3\nimport json, pathlib, sys\n"
        f"pathlib.Path({str(arguments)!r}).write_text('\\n'.join(sys.argv[1:]))\n"
        "print(json.dumps({'channel': 'Artist - Topic'}))\n"
    )
    executable.chmod(0o755)
    settings = replace(settings, ytdlp=str(executable), cookies="/config/cookies")
    assert ORIGINAL_PROBE(Backend(settings), "https://youtu.be/abc") == {
        "channel": "Artist - Topic"
    }
    args = arguments.read_text().splitlines()
    assert "--dump-single-json" in args
    assert "--no-download" in args
    assert args[args.index("--cookies") + 1] == "/config/cookies"


def test_real_probe_failure_moves_job_to_error(settings, tmp_path, monkeypatch):
    from dataclasses import replace

    executable = tmp_path / "fake-yt-dlp"
    executable.write_text("#!/usr/bin/env python3\nimport sys\nsys.exit(7)\n")
    executable.chmod(0o755)
    monkeypatch.setattr(Backend, "probe_metadata", ORIGINAL_PROBE)
    path = write_queue_file("https://youtu.be/fail", settings.queue_dir)
    Backend(replace(settings, ytdlp=str(executable))).process_file(path)
    assert (settings.queue_dir / "error" / path.name).exists()


def test_shutdown_during_probe_preserves_job(settings, tmp_path, monkeypatch):
    from dataclasses import replace

    executable = tmp_path / "fake-yt-dlp"
    ready = tmp_path / "probe-ready"
    executable.write_text(
        "#!/usr/bin/env python3\nimport os, pathlib, signal, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        f"pathlib.Path({str(ready)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(60)\n"
    )
    executable.chmod(0o755)
    monkeypatch.setattr(Backend, "probe_metadata", ORIGINAL_PROBE)
    path = write_queue_file("https://youtu.be/interrupted", settings.queue_dir)
    backend = Backend(replace(settings, ytdlp=str(executable)))
    thread = threading.Thread(target=backend.process_file, args=(path,))
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not ready.exists():
            assert thread.is_alive()
            assert time.monotonic() < deadline
            time.sleep(0.02)
        backend.stop()
        thread.join(timeout=5)
        assert not thread.is_alive()
        assert path.exists()
        assert not (settings.queue_dir / "error").exists()
    finally:
        backend.stop()
        thread.join(timeout=5)
        if ready.exists():
            try:
                os.killpg(int(ready.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_music_playlist_is_not_restricted_to_single_video(settings):
    path = write_queue_file(
        "https://music.youtube.com/playlist?list=abc",
        settings.queue_dir,
        metadata={"type": "music"},
    )
    with patch("cliptube.backend.subprocess.Popen") as popen:
        popen.return_value.wait.return_value = 0
        Backend(settings).process_file(path)
    cmd = popen.call_args.args[0]
    assert "-x" in cmd
    assert "--no-playlist" not in cmd


@pytest.mark.parametrize(
    "text", ["https://example.com/\n", "https://youtu.be/a\nhttps://youtu.be/b"]
)
def test_invalid_job_moves_to_error(settings, text):
    settings.queue_dir.mkdir()
    path = settings.queue_dir / "invalid.txt"
    path.write_text(text)
    with patch("cliptube.backend.subprocess.Popen") as popen:
        Backend(settings).process_file(path)
    popen.assert_not_called()
    assert (settings.queue_dir / "error" / path.name).read_text() == text


def test_failed_download_moves_to_error(settings):
    path = write_queue_file("https://youtu.be/fail", settings.queue_dir)
    with patch("cliptube.backend.subprocess.Popen") as popen:
        popen.return_value.wait.return_value = 1
        Backend(settings).process_file(path)
    assert (settings.queue_dir / "error" / path.name).exists()


def test_optional_config_and_cookies_are_passed(settings):
    from dataclasses import replace

    settings = replace(
        settings, cookies="/config/cookies", ytdlp_config="/config/yt-dlp"
    )
    path = write_queue_file("https://youtu.be/abc", settings.queue_dir)
    with patch("cliptube.backend.subprocess.Popen") as popen:
        popen.return_value.wait.return_value = 0
        Backend(settings).process_file(path)
    cmd = popen.call_args.args[0]
    assert cmd[cmd.index("--cookies") + 1] == "/config/cookies"
    assert cmd[cmd.index("--config-locations") + 1] == "/config/yt-dlp"


def test_real_subprocess_and_queue_archive(settings, tmp_path):
    from dataclasses import replace

    executable = tmp_path / "fake-yt-dlp"
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import pathlib, sys\n"
        f"pathlib.Path({str(tmp_path / 'arguments')!r}).write_text('\\n'.join(sys.argv[1:]))\n"
    )
    executable.chmod(0o755)
    settings = replace(settings, ytdlp=str(executable))
    path = write_queue_file("https://youtu.be/real-process", settings.queue_dir)
    Backend(settings).process_file(path)
    assert (settings.queue_dir / "completed" / path.name).exists()
    assert "https://youtu.be/real-process" in (tmp_path / "arguments").read_text()


def test_interrupted_download_remains_queued(settings):
    path = write_queue_file("https://youtu.be/interrupted", settings.queue_dir)
    backend = Backend(settings)
    process = Mock()
    process.wait.side_effect = lambda **kwargs: (backend.stopping.set(), -15)[1]
    with patch("cliptube.backend.subprocess.Popen", return_value=process):
        backend.process_file(path)
    assert path.exists()
    assert not (settings.queue_dir / "error").exists()


def test_sigterm_stops_download_and_retains_job(tmp_path):
    executable = tmp_path / "fake-yt-dlp"
    ready = tmp_path / "ready"
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import os, pathlib, signal, sys, time\n"
        "if '--dump-single-json' in sys.argv:\n"
        "    print('{}')\n"
        "    sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        f"pathlib.Path({str(ready)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(60)\n"
    )
    executable.chmod(0o755)
    queue = tmp_path / "queue"
    job = write_queue_file("https://youtu.be/interrupted", queue)
    config = tmp_path / "backend.cfg"
    config.write_text(
        f"[backend]\nqueue_dir={queue}\nvideo_output=x\nplaylist_output=y\n"
        f"ytdlp={executable}\npoll_interval=0.1\n"
    )
    service = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "from cliptube.backend import main; main()",
            "--config",
            str(config),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 5
        while not ready.exists():
            assert service.poll() is None
            assert time.monotonic() < deadline
            time.sleep(0.02)
        service.terminate()
        assert service.wait(timeout=6) == 0
        assert job.exists()
        assert not (queue / "error").exists()
    finally:
        if service.poll() is None:
            service.kill()
            service.wait()
        if ready.exists():
            try:
                os.killpg(int(ready.read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_atomic_publish_cleans_temporary_file_on_rename_failure(tmp_path):
    with (
        patch("cliptube.dropqueue.os.replace", side_effect=OSError("unavailable")),
        pytest.raises(OSError, match="unavailable"),
    ):
        write_queue_file("https://youtu.be/abc", tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_publish_renames_only_after_content_is_complete(tmp_path):
    replace = os.replace

    def check_rename(source, target):
        assert source.suffix == ".tmp"
        assert not target.exists()
        assert source.read_text() == "https://youtu.be/abc\n"
        replace(source, target)

    with patch("cliptube.dropqueue.os.replace", side_effect=check_rename):
        path = write_queue_file("https://youtu.be/abc", tmp_path)
    assert path.read_text() == "https://youtu.be/abc\n"


def test_notification_posts_to_configured_topic(settings):
    from dataclasses import replace

    settings = replace(settings, ntfy_url="https://ntfy.example", ntfy_topic="media")
    path = write_queue_file("https://youtu.be/abc", settings.queue_dir)
    with (
        patch("cliptube.backend.subprocess.Popen") as popen,
        patch("cliptube.backend.urlopen") as post,
    ):

        def finish(cmd, **kwargs):
            from pathlib import Path

            Path(cmd[cmd.index("--print-to-file") + 2]).write_text("abc\n")
            return popen.return_value

        popen.side_effect = finish
        popen.return_value.wait.return_value = 0
        Backend(settings).process_file(path)
    request = post.call_args.args[0]
    assert request.full_url == "https://ntfy.example/media"
    assert request.get_method() == "POST"
    assert request.data == b"Download finished: https://youtu.be/abc"


@pytest.mark.parametrize("downloaded", [True, False])
def test_subscription_notifications_only_for_downloads(settings, downloaded):
    from dataclasses import replace

    settings = replace(settings, ntfy_url="https://ntfy.example", ntfy_topic="media")
    path = write_queue_file(
        "https://youtu.be/abc",
        settings.queue_dir,
        metadata={"source": "subscription", "channel": "動画", "title": "Café"},
    )

    def spawn(cmd, **kwargs):
        if downloaded:
            from pathlib import Path

            marker = cmd[cmd.index("--print-to-file") + 2]
            Path(marker).write_text("abc\n")
        process = Mock()
        process.wait.return_value = 0
        return process

    with (
        patch("cliptube.backend.subprocess.Popen", side_effect=spawn),
        patch("cliptube.backend.urlopen") as post,
    ):
        Backend(settings).process_file(path)
    assert (settings.queue_dir / "completed" / path.name).exists()
    if downloaded:
        request = post.call_args.args[0]
        assert request.full_url == "https://ntfy.example/"
        data = json.loads(request.data)
        assert data["title"] == "New Subscription: 動画 - Café"
        assert data["tags"] == ["video", "subscription"]
    else:
        post.assert_not_called()


def test_invalid_subscription_metadata_is_rejected(settings):
    path = write_queue_file(
        "https://youtu.be/abc",
        settings.queue_dir,
        metadata={"source": "subscription", "channel": "channel"},
    )
    with patch("cliptube.backend.subprocess.Popen") as popen:
        Backend(settings).process_file(path)
    popen.assert_not_called()
    assert (settings.queue_dir / "error" / path.name).exists()


def test_poller_runs_in_background_and_stops(settings, tmp_path):
    from cliptube.subscriptions import SubscriptionSettings

    started = threading.Event()
    stopped = threading.Event()
    subscriptions = SubscriptionSettings(
        True,
        tmp_path / "channels",
        tmp_path / "state",
        "2026-12-26T10:00:00Z",
        1800,
        True,
    )

    def run_poller(_settings, _queue, stop_event):
        poller = Mock()

        def wait_until_stopped():
            started.set()
            stop_event.wait(5)
            stopped.set()

        poller.run.side_effect = wait_until_stopped
        return poller

    backend = Backend(settings, subscriptions)
    with patch("cliptube.backend.SubscriptionPoller", side_effect=run_poller):
        service = threading.Thread(target=backend.run)
        service.start()
        try:
            assert started.wait(2)
            backend.stop()
            service.join(timeout=3)
            assert not service.is_alive()
            assert stopped.is_set()
        finally:
            backend.stop()
            service.join(timeout=3)


@pytest.mark.parametrize("invalid", [False, True])
def test_invalid_channel_list_does_not_stop_downloads_and_recovers(
    settings, tmp_path, caplog, invalid
):
    from dataclasses import replace

    from cliptube.subscriptions import SubscriptionSettings

    channels = tmp_path / "channels"
    if invalid:
        channels.write_text("invalid-channel\n")
    subscriptions = SubscriptionSettings(
        True,
        channels,
        tmp_path / "state",
        "2026-12-26T10:00:00Z",
        0.05,
        True,
    )
    settings = replace(settings, poll_interval=0.05)
    path = write_queue_file("https://youtu.be/manual", settings.queue_dir)
    backend = Backend(settings, subscriptions)
    response = MagicMock()
    response.__enter__.return_value.read.return_value = b"feed"
    with (
        patch("cliptube.backend.subprocess.Popen") as popen,
        patch("cliptube.subscriptions.urlopen", return_value=response),
        patch("cliptube.subscriptions.parse_feed", return_value=(None, [])),
    ):
        popen.return_value.wait.return_value = 0
        service = threading.Thread(target=backend.run)
        service.start()
        try:
            deadline = time.monotonic() + 5
            while (
                "Cannot read subscription channels" not in caplog.text
                or not (settings.queue_dir / "completed" / path.name).exists()
            ):
                assert service.is_alive()
                assert time.monotonic() < deadline
                time.sleep(0.02)
            channels.write_text("UCfirst\n")
            while not subscriptions.state_file.exists():
                assert service.is_alive()
                assert time.monotonic() < deadline
                time.sleep(0.02)
        finally:
            backend.stop()
            service.join(timeout=3)
        assert not service.is_alive()


def test_poller_state_persistence_error_stops_backend(settings, tmp_path):
    from cliptube.subscriptions import SubscriptionSettings

    channels = tmp_path / "channels"
    channels.write_text("")
    subscriptions = SubscriptionSettings(
        True, channels, tmp_path / "state", "2026-12-26T10:00:00Z", 1800, True
    )
    with (
        patch(
            "cliptube.subscriptions.atomic_write_text", side_effect=OSError("disk full")
        ),
        pytest.raises(RuntimeError, match="poller failed"),
    ):
        Backend(settings, subscriptions).run()


@pytest.mark.skipif(shutil.which("yt-dlp") is None, reason="yt-dlp not installed")
def test_ytdlp_completion_marker_is_absent_for_archive_skip(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "video.mp4").write_bytes(b"test media")
    handler = partial(SimpleHTTPRequestHandler, directory=str(source))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        marker = tmp_path / "marker"
        command = [
            "yt-dlp",
            "--ignore-config",
            "--download-archive",
            str(tmp_path / "archive"),
            "--match-filter",
            "!is_live & !is_upcoming",
            "--print-to-file",
            "after_move:%(id)s",
            str(marker),
            "-o",
            str(tmp_path / "download.%(ext)s"),
            f"http://127.0.0.1:{server.server_port}/video.mp4",
        ]
        subprocess.run(command, check=True, capture_output=True, timeout=30)
        assert marker.read_text().strip()
        marker.unlink()
        subprocess.run(command, check=True, capture_output=True, timeout=30)
        assert not marker.exists()
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


@pytest.mark.skipif(
    not all(shutil.which(tool) for tool in ("yt-dlp", "ffmpeg", "ffprobe")),
    reason="yt-dlp and ffmpeg tools required",
)
def test_real_audio_extraction_embeds_tags_and_thumbnail(tmp_path):
    import wave
    from pathlib import Path

    from cliptube.music import MusicSettings, music_arguments

    source = tmp_path / "source"
    source.mkdir()
    with wave.open(str(source / "track.wav"), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(48000)
        stream.writeframes(b"\x00\x00" * 48000)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=red:s=64x64",
            "-frames:v",
            "1",
            "-threads",
            "1",
            str(source / "cover.jpg"),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    handler = partial(SimpleHTTPRequestHandler, directory=str(source))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        info = tmp_path / "track.info.json"
        info.write_text(
            json.dumps({
                "id": "testtrack",
                "title": "Title",
                "track": "Song",
                "artist": "Artist",
                "album": "Album",
                "ext": "wav",
                "url": f"{base}/track.wav",
                "extractor": "generic",
                "extractor_key": "Generic",
                "thumbnails": [{"url": f"{base}/cover.jpg", "ext": "jpg", "id": "0"}],
            })
        )
        template = str(tmp_path / "music" / "%(artist)s" / "%(title)s.%(ext)s")
        marker = tmp_path / "downloaded"
        command = [
            "yt-dlp",
            "--ignore-config",
            "--download-archive",
            str(tmp_path / "music-archive"),
            "--no-match-filters",
            "--match-filter",
            "!is_live & !is_upcoming",
            *music_arguments(MusicSettings(template, "opus")),
            "--print-to-file",
            "after_move:%(.{artist,uploader,track,title})j",
            str(marker),
            "--load-info-json",
            str(info),
        ]
        subprocess.run(command, check=True, capture_output=True, text=True, timeout=60)
        details = json.loads(marker.read_text())
        assert details["artist"] == "Artist"
        assert details["track"] == "Song"
        output = Path(tmp_path / "music" / "Artist" / "Title.opus")
        assert output.exists()
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_format",
                "-show_streams",
                "-of",
                "json",
                str(output),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        probe = json.loads(result.stdout)
        tags = {
            key.lower(): value for key, value in probe["format"].get("tags", {}).items()
        }
        for stream in probe["streams"]:
            tags.update({
                key.lower(): value for key, value in stream.get("tags", {}).items()
            })
        assert tags["artist"] == "Artist"
        assert tags["album"] == "Album"
        assert tags["title"] == "Song"
        assert any(
            stream.get("disposition", {}).get("attached_pic") == 1
            for stream in probe["streams"]
        )
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def test_notification_failure_does_not_repeat_download(settings, caplog):
    from dataclasses import replace

    settings = replace(settings, ntfy_url="https://ntfy.example", ntfy_topic="media")
    path = write_queue_file("https://youtu.be/abc", settings.queue_dir)
    with (
        patch("cliptube.backend.subprocess.Popen") as popen,
        patch("cliptube.backend.urlopen", side_effect=OSError("offline")),
    ):

        def finish(cmd, **kwargs):
            from pathlib import Path

            Path(cmd[cmd.index("--print-to-file") + 2]).write_text("abc\n")
            return popen.return_value

        popen.side_effect = finish
        popen.return_value.wait.return_value = 0
        Backend(settings).process_file(path)
    assert (settings.queue_dir / "completed" / path.name).exists()
    assert "notification failed" in caplog.text


def test_config_reads_literal_output_templates(tmp_path):
    path = tmp_path / "backend.cfg"
    path.write_text(
        "[backend]\nqueue_dir=/queue\nvideo_output=/media/%(title)s.%(ext)s\n"
        "playlist_output=/media/%(playlist_title)s/%(title)s.%(ext)s\n"
        "subscription_output=/subs/%(upload_date>%Y-%m-%d)s/%(channel)s/%(title)s.%(ext)s\n"
    )
    settings = BackendSettings.read(path)
    assert settings.video_output == "/media/%(title)s.%(ext)s"
    assert settings.subscription_output == (
        "/subs/%(upload_date>%Y-%m-%d)s/%(channel)s/%(title)s.%(ext)s"
    )


def test_legacy_backend_config_uses_subscription_default(tmp_path):
    path = tmp_path / "backend.cfg"
    path.write_text(
        "[backend]\nqueue_dir=/queue\nvideo_output=old-videos\nplaylist_output=old-playlists\n"
    )
    settings = BackendSettings.read(path)
    assert settings.video_output == "old-videos"
    assert settings.playlist_output == "old-playlists"
    assert settings.subscription_output == DEFAULT_SUBSCRIPTION_OUTPUT


def test_legacy_backend_config_uses_mounted_music_default(tmp_path):
    from cliptube.music import DEFAULT_MUSIC_OUTPUT, music_settings

    path = tmp_path / "backend.cfg"
    path.write_text(
        "[backend]\nqueue_dir=/queue\nvideo_output=videos\nplaylist_output=playlists\n"
    )
    assert BackendSettings.read(path).music.output.startswith("/music/")
    import configparser

    config = configparser.ConfigParser()
    assert music_settings(config, "mediaserver").output == DEFAULT_MUSIC_OUTPUT
    assert DEFAULT_MUSIC_OUTPUT.startswith("/downloads/Music/")


def test_empty_subscription_template_is_rejected(tmp_path):
    path = tmp_path / "backend.cfg"
    path.write_text(
        "[backend]\nqueue_dir=/queue\nvideo_output=x\nplaylist_output=y\nsubscription_output=\n"
    )
    with pytest.raises(ValueError, match="subscription_output"):
        BackendSettings.read(path)


@pytest.mark.parametrize("audio_format", ["opus", "m4a", "mp3"])
def test_backend_music_format_configuration(tmp_path, audio_format):
    path = tmp_path / "backend.cfg"
    path.write_text(
        "[backend]\nqueue_dir=/queue\nvideo_output=x\nplaylist_output=y\n"
        f"audio_format={audio_format}\n"
        "music_output=/music/%(artist)s/%(title)s.%(ext)s\n"
        "music_download_archive=/config/custom-music-archive.txt\n"
    )
    settings = BackendSettings.read(path)
    assert settings.music.audio_format == audio_format
    assert settings.music.output == "/music/%(artist)s/%(title)s.%(ext)s"
    assert settings.music_download_archive == "/config/custom-music-archive.txt"


def test_invalid_audio_format_is_rejected(tmp_path):
    path = tmp_path / "backend.cfg"
    path.write_text(
        "[backend]\nqueue_dir=/queue\nvideo_output=x\nplaylist_output=y\naudio_format=wav\n"
    )
    with pytest.raises(ValueError, match="audio_format"):
        BackendSettings.read(path)


def test_subscription_music_opt_in_is_read_from_config(tmp_path):
    path = tmp_path / "backend.cfg"
    path.write_text(
        "[backend]\nqueue_dir=/queue\nvideo_output=x\nplaylist_output=y\n"
        "[subscriptions]\nclassify_music=true\n"
    )
    assert BackendSettings.read(path).classify_subscription_music


@pytest.mark.skipif(shutil.which("yt-dlp") is None, reason="yt-dlp not installed")
def test_ytdlp_subscription_template_formats_date_and_sanitizes_names(tmp_path):
    info = tmp_path / "video.info.json"
    info.write_text(
        json.dumps({
            "id": "test",
            "title": 'Video: "Title"?',
            "channel": "Channel: One|Two",
            "upload_date": "20261226",
            "ext": "mp4",
            "url": "https://example.invalid/video.mp4",
            "extractor": "generic",
            "extractor_key": "Generic",
        })
    )
    command = [
        "yt-dlp",
        "--ignore-config",
        "--windows-filenames",
        "--simulate",
        "--print",
        "filename",
        "-o",
        DEFAULT_SUBSCRIPTION_OUTPUT,
        "--load-info-json",
        str(info),
    ]
    result = subprocess.run(
        command, check=True, capture_output=True, text=True, timeout=30
    )
    from pathlib import PurePosixPath

    output = PurePosixPath(result.stdout.strip())
    assert output.parts[:4] == ("/", "downloads", "Subscriptions", "2026-12-26")
    assert len(output.parts) == 6
    assert all(not set(part) & set('\\:*?"<>|') for part in output.parts[4:])


def test_rejects_incomplete_ntfy_config(tmp_path):
    path = tmp_path / "backend.cfg"
    path.write_text(
        "[backend]\nqueue_dir=/queue\nvideo_output=x\nplaylist_output=y\n"
        "ntfy_url=https://ntfy.example\n"
    )
    with pytest.raises(ValueError, match="Both ntfy"):
        BackendSettings.read(path)
