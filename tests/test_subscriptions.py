# Copyright (C) 2026 ccdale
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License, version 3 or later.
# This program is distributed WITHOUT ANY WARRANTY; see LICENSE for details.
import configparser
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from xml.sax.saxutils import escape

import pytest

from cliptube.subscriptions import (
    SubscriptionPoller,
    SubscriptionSettings,
    read_channels,
)


def feed(entries):
    parts = [
        '<feed xmlns="http://www.w3.org/2005/Atom" '
        'xmlns:yt="http://www.youtube.com/xml/schemas/2015">'
    ]
    for video_id, published, url in entries:
        parts.append(
            f"<entry><yt:videoId>{video_id}</yt:videoId><title>Title {video_id}</title>"
            "<author><name>Channel &amp; More</name></author>"
            f"<published>{published.isoformat()}</published>"
            f'<link rel="alternate" href="{escape(url)}"/></entry>'
        )
    return ("".join(parts) + "</feed>").encode()


@pytest.fixture
def options(tmp_path):
    now = datetime.now(UTC).replace(microsecond=0)
    channels = tmp_path / "channels"
    channels.write_text("# comment\nUCfirst\n\nUCfirst # duplicate\n")
    return SubscriptionSettings(
        True,
        channels,
        tmp_path / "state.json",
        (now - timedelta(hours=2)).isoformat(),
        1800,
        True,
    )


def mock_response(payload):
    from unittest.mock import MagicMock

    response = MagicMock()
    response.__enter__.return_value.read.return_value = payload
    return response


def test_comment_parsing_and_invalid_channel(options):
    assert read_channels(options.channels_file) == ["UCfirst"]
    options.channels_file.write_text("UCfirst\nnot-a-channel\n")
    with pytest.raises(ValueError, match="Invalid channel ID"):
        read_channels(options.channels_file)


def test_cutoff_seen_shorts_and_atomic_state(options, tmp_path):
    since = datetime.fromisoformat(options.initial_since)
    entries = [
        ("old", since - timedelta(seconds=1), "https://youtu.be/old"),
        ("equal", since, "https://youtu.be/equal"),
        ("new", since + timedelta(minutes=1), "https://youtu.be/new"),
        ("seen", since + timedelta(minutes=2), "https://youtu.be/seen"),
        ("short", since + timedelta(minutes=3), "https://youtube.com/shorts/short"),
    ]
    options.state_file.write_text(
        json.dumps({
            "last_published": since.isoformat(),
            "seen_video_ids": {"seen": (since + timedelta(minutes=2)).isoformat()},
        })
    )
    queue = tmp_path / "queue"
    with patch(
        "cliptube.subscriptions.urlopen", return_value=mock_response(feed(entries))
    ) as fetch:
        poller = SubscriptionPoller(options, queue)
        poller.poll()
        poller.poll()
    assert fetch.call_args.args[0].endswith("channel_id=UCfirst")
    assert fetch.call_args.kwargs["timeout"] == 10
    jobs = list(queue.glob("*.txt"))
    assert len(jobs) == 1
    assert json.loads(jobs[0].read_text()) == {
        "url": "https://youtu.be/new",
        "source": "subscription",
        "channel": "Channel & More",
        "title": "Title new",
    }
    state = json.loads(options.state_file.read_text())
    assert set(state["seen_video_ids"]) == {"seen", "new"}
    assert datetime.fromisoformat(state["last_published"]) == entries[-1][1]
    assert not list(options.state_file.parent.glob("*.tmp"))


def test_failed_channel_does_not_lose_earlier_video(options, tmp_path):
    options.channels_file.write_text("UCfirst\nUCsecond\n")
    since = datetime.fromisoformat(options.initial_since)
    first = feed([("first", since + timedelta(minutes=1), "https://youtu.be/first")])
    second = feed([("second", since + timedelta(minutes=2), "https://youtu.be/second")])
    poller = SubscriptionPoller(options, tmp_path / "queue")
    with patch(
        "cliptube.subscriptions.urlopen",
        side_effect=[
            OSError("offline"),
            mock_response(second),
            mock_response(first),
            mock_response(second),
        ],
    ):
        poller.poll()
        poller.poll()
    jobs = [
        json.loads(p.read_text())["url"] for p in (tmp_path / "queue").glob("*.txt")
    ]
    assert set(jobs) == {"https://youtu.be/first", "https://youtu.be/second"}
    state = json.loads(options.state_file.read_text())
    assert datetime.fromisoformat(state["last_published"]) == since + timedelta(
        minutes=2
    )


def test_initial_cutoff_and_shorts_can_be_disabled(options, tmp_path):
    from dataclasses import replace

    options = replace(options, skip_shorts=False)
    since = datetime.fromisoformat(options.initial_since)
    entries = [
        ("old", since, "https://youtu.be/old"),
        ("short", since + timedelta(minutes=1), "https://youtube.com/shorts/short"),
    ]
    with patch(
        "cliptube.subscriptions.urlopen", return_value=mock_response(feed(entries))
    ):
        SubscriptionPoller(options, tmp_path / "queue").poll()
    jobs = list((tmp_path / "queue").glob("*.txt"))
    assert len(jobs) == 1
    assert json.loads(jobs[0].read_text())["url"] == "https://youtube.com/shorts/short"
    state = json.loads(options.state_file.read_text())
    assert set(state["seen_video_ids"]) == {"short"}


def test_prunes_seen_ids_older_than_ninety_days(options, tmp_path):
    since = datetime.fromisoformat(options.initial_since)
    options.state_file.write_text(
        json.dumps({
            "last_published": since.isoformat(),
            "seen_video_ids": {
                "old": (datetime.now(UTC) - timedelta(days=91)).isoformat(),
                "recent": (datetime.now(UTC) - timedelta(days=89)).isoformat(),
            },
        })
    )
    with patch("cliptube.subscriptions.urlopen", return_value=mock_response(feed([]))):
        SubscriptionPoller(options, tmp_path / "queue").poll()
    assert set(json.loads(options.state_file.read_text())["seen_video_ids"]) == {
        "recent"
    }


def test_corrupt_state_is_not_reset(options, tmp_path):
    options.state_file.write_text("{invalid")
    with pytest.raises(ValueError):
        SubscriptionPoller(options, tmp_path / "queue").poll()
    assert options.state_file.read_text() == "{invalid"


def test_queue_write_failure_does_not_advance_state(options, tmp_path):
    since = datetime.fromisoformat(options.initial_since)
    options.state_file.write_text(
        json.dumps({
            "last_published": since.isoformat(),
            "seen_video_ids": {},
        })
    )
    before = options.state_file.read_text()
    entries = [("new", since + timedelta(minutes=1), "https://youtu.be/new")]
    with (
        patch(
            "cliptube.subscriptions.urlopen", return_value=mock_response(feed(entries))
        ),
        patch(
            "cliptube.subscriptions.write_queue_file", side_effect=OSError("disk full")
        ),
        pytest.raises(OSError, match="disk full"),
    ):
        SubscriptionPoller(options, tmp_path / "queue").poll()
    assert options.state_file.read_text() == before


def test_settings_disabled_by_default():
    settings = SubscriptionSettings.read(configparser.ConfigParser())
    assert not settings.enabled
