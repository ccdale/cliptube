# Copyright (C) 2026 ccdale
# Modified by ccdale on 2026-12-28.
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License, version 3 or later.
# This program is distributed WITHOUT ANY WARRANTY; see LICENSE for details.
import configparser
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from urllib.error import HTTPError
from xml.sax.saxutils import escape

import pytest

from cliptube.subscriptions import (
    SubscriptionPoller,
    SubscriptionSettings,
    read_channels,
)


def feed(entries, channel_name=None):
    parts = [
        '<feed xmlns="http://www.w3.org/2005/Atom" '
        'xmlns:yt="http://www.youtube.com/xml/schemas/2015">'
    ]
    if channel_name:
        parts.append(f"<author><name>{escape(channel_name)}</name></author>")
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


def test_late_entries_use_lookback_without_crossing_initial_cutoff(options, tmp_path):
    from dataclasses import replace

    now = datetime.now(UTC).replace(microsecond=0)
    options = replace(options, initial_since=(now - timedelta(days=100)).isoformat())
    since = datetime.fromisoformat(options.initial_since)
    first = ("first", now - timedelta(days=1), "https://youtu.be/first")
    equal = ("equal", first[1], "https://youtu.be/equal")
    delayed = ("delayed", now - timedelta(days=3), "https://youtu.be/delayed")
    expired = ("expired", now - timedelta(days=91), "https://youtu.be/expired")
    initial = ("initial", since, "https://youtu.be/initial")
    with patch(
        "cliptube.subscriptions.urlopen",
        side_effect=[
            mock_response(feed([first, initial])),
            mock_response(feed([first, equal, delayed, expired, initial])),
            mock_response(feed([first, equal, delayed, expired, initial])),
        ],
    ):
        for _ in range(3):
            SubscriptionPoller(options, tmp_path / "queue").poll()
    jobs = [
        json.loads(p.read_text())["url"] for p in (tmp_path / "queue").glob("*.txt")
    ]
    assert set(jobs) == {
        "https://youtu.be/first",
        "https://youtu.be/equal",
        "https://youtu.be/delayed",
    }
    assert len(jobs) == 3


def test_legacy_state_migration_keeps_checkpoint_boundary(options, tmp_path):
    checkpoint = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=10)
    options.state_file.write_text(
        json.dumps({
            "last_published": checkpoint.isoformat(),
            "seen_video_ids": {},
            "channel_cursors": {"UCfirst": checkpoint.isoformat()},
        })
    )
    entries = [
        ("before", checkpoint - timedelta(seconds=1), "https://youtu.be/before"),
        ("equal", checkpoint, "https://youtu.be/equal"),
        ("after", checkpoint + timedelta(seconds=1), "https://youtu.be/after"),
    ]
    with patch(
        "cliptube.subscriptions.urlopen", return_value=mock_response(feed(entries))
    ):
        SubscriptionPoller(options, tmp_path / "queue").poll()
    jobs = [
        json.loads(p.read_text())["url"] for p in (tmp_path / "queue").glob("*.txt")
    ]
    assert set(jobs) == {"https://youtu.be/equal", "https://youtu.be/after"}
    state = json.loads(options.state_file.read_text())
    assert datetime.fromisoformat(state["channel_cutoffs"]["UCfirst"]) < checkpoint


def test_names_and_inactive_channels_persist_and_can_be_reactivated(options, tmp_path):
    options.channels_file.write_text("UCfirst\nUCsecond\n")
    not_found = HTTPError("https://youtube.com/feed", 404, "Not Found", {}, None)
    poller = SubscriptionPoller(options, tmp_path / "queue")
    with patch(
        "cliptube.subscriptions.urlopen",
        side_effect=[
            mock_response(feed([], channel_name="First & Channel")),
            mock_response(feed([], channel_name="Second Channel")),
            not_found,
            mock_response(feed([])),
            not_found,
            mock_response(feed([])),
            not_found,
            mock_response(feed([])),
            mock_response(feed([])),
        ],
    ) as fetch:
        for _ in range(5):
            poller.poll()
    state = json.loads(options.state_file.read_text())
    assert state["channel_names"] == {
        "UCfirst": "First & Channel",
        "UCsecond": "Second Channel",
    }
    assert state["inactive_channels"] == ["UCfirst"]
    assert "UCfirst" not in state["channel_404_counts"]
    assert fetch.call_count == 9
    assert options.channels_file.read_text() == "UCfirst\nUCsecond\n"

    state["inactive_channels"].remove("UCfirst")
    options.state_file.write_text(json.dumps(state))
    with patch(
        "cliptube.subscriptions.urlopen",
        return_value=mock_response(feed([], channel_name="Renamed Channel")),
    ) as fetch:
        SubscriptionPoller(options, tmp_path / "queue").poll()
    assert fetch.call_count == 2
    state = json.loads(options.state_file.read_text())
    assert not state["inactive_channels"]
    assert state["channel_names"]["UCfirst"] == "Renamed Channel"


@pytest.mark.parametrize(
    "interruption",
    [
        mock_response(feed([])),
        OSError("offline"),
        HTTPError("url", 503, "busy", {}, None),
    ],
)
def test_only_consecutive_404s_mark_channel_inactive(options, tmp_path, interruption):
    not_found = HTTPError("url", 404, "Not Found", {}, None)
    with patch(
        "cliptube.subscriptions.urlopen",
        side_effect=[not_found, not_found, interruption, not_found, not_found],
    ):
        for _ in range(5):
            SubscriptionPoller(options, tmp_path / "queue").poll()
    state = json.loads(options.state_file.read_text())
    assert state["channel_404_counts"] == {"UCfirst": 2}
    assert state["inactive_channels"] == []
    assert "UCfirst" not in state["channel_names"]


def test_missing_feed_is_inactivated_without_name_lookup(options, tmp_path):
    not_found = HTTPError("url", 404, "Not Found", {}, None)
    with patch("cliptube.subscriptions.urlopen", side_effect=not_found) as fetch:
        poller = SubscriptionPoller(options, tmp_path / "queue")
        for _ in range(4):
            poller.poll()
    state = json.loads(options.state_file.read_text())
    assert state["inactive_channels"] == ["UCfirst"]
    assert state["channel_names"] == {}
    assert fetch.call_count == 3


def test_channel_name_falls_back_to_entry_author(options, tmp_path):
    since = datetime.fromisoformat(options.initial_since)
    with patch(
        "cliptube.subscriptions.urlopen",
        return_value=mock_response(feed([("old", since, "https://youtu.be/old")])),
    ):
        SubscriptionPoller(options, tmp_path / "queue").poll()
    assert json.loads(options.state_file.read_text())["channel_names"] == {
        "UCfirst": "Channel & More"
    }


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


@pytest.mark.parametrize("cutoffs", [None, {}])
def test_invalid_channel_cutoffs_do_not_reset_state(options, tmp_path, cutoffs):
    timestamp = options.initial_since
    state = {
        "last_published": timestamp,
        "seen_video_ids": {},
        "channel_cursors": {"UCfirst": timestamp},
        "channel_cutoffs": cutoffs,
    }
    options.state_file.write_text(json.dumps(state))
    with pytest.raises(TypeError, match="Invalid subscription state|cutoffs"):
        SubscriptionPoller(options, tmp_path / "queue").poll()
    assert json.loads(options.state_file.read_text()) == state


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
