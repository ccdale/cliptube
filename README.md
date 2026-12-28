<!-- Modified by ccdale on 2026-12-28. -->
# cliptube

cliptube watches clipboard changes for media links, then queues downloads locally.

Legacy/removed workflow reference (pre-cleanup snapshot):

- https://github.com/ccdale/cliptube/tree/3d21d05da03d79f84a2bfb7ce99ba8d3698ac8a5

Current support:

- YouTube videos
- YouTube playlists
- YouTube Music links and automatically detected Topic/Art Track uploads (audio)
- BBC iPlayer TV and BBC Sounds radio episode/series links (written as get_iplayer PVR files)

The project includes:

- A clipboard watcher service (`cliptube`) that discovers new URLs.
- A local queue worker, or an optional NAS drop-folder client and backend.

## How It Works

1. `cliptube` reads GNOME Clipboard Indicator history (the default), or watches the live X11/Wayland clipboard.
2. New URLs are classified as video, playlist, YouTube Music, or BBC programme links.
3. BBC links are queued to write get_iplayer PVR files when `[bbc].enabled` is true.
4. By default, other URLs are queued into a local worker, which runs:
	- `yt-dlp` for video URLs
	- `yt-dlp` with `[youtube].playlist_output` for playlists
   In drop mode the worker instead publishes a URL file for the NAS backend.
   Explicit YouTube Music links are extracted as audio in local mode too.
5. Every accepted URL is recorded in `~/.config/cliptube.history` before processing.
   Pending and interrupted tasks are restored on next startup; completed and failed tasks are not repeated.

## Requirements

- Python 3.11+
- `uv` (for dependency and run workflow)
- A working `yt-dlp` binary
- For GNOME history: Clipboard Indicator history file at the configured path
- For X11/XFCE event watching: `clipnotify` and `xclip` (or `xsel`)
- For Wayland event watching: `wl-clipboard` (`wl-paste`); the compositor must support its watch protocol

## Install For Development

From this repository root:

```bash
uv sync
```

## Configuration

cliptube reads config from:

```text
~/.config/cliptube.cfg
```

If this file does not exist, runtime will fail with a config-not-found error.

A sample config is provided in `configs/cliptube.cfg`.

Important keys:

- `[mediaserver].ytdlpbin`: path to `yt-dlp` binary
- `[mediaserver].music_output` and `audio_format`: local music output template and
  audio format (`opus`, `m4a`, or `mp3`); choose a path writable on the desktop
- `[youtube].mode`: `local` (default) or `drop`; `[youtube].queue_dir` sets the shared folder
- `[youtube].playlist_output`: local playlist output template, using literal `%` characters
- `[gnomeclipindicator].histfile`: clipboard history JSON file to read
- `[gnomeclipindicator].sleeptime`: poll interval for clipboard checks
- `[bbc].enabled`: whether BBC iPlayer and BBC Sounds URLs generate PVR files (`true` by default)
- `[bbc].pvrdir`: directory for generated get_iplayer PVR files; defaults to `/mnt/nas/docker/get_iplayer/config/.get_iplayer/pvr`

See [bbc_iplayer.md](./bbc_iplayer.md) for the get_iplayer Docker Compose setup,
PVR directory mapping, and supported BBC URL examples.

### Clipboard sources

Existing installations continue using GNOME history. To try the new desktop backends:

```ini
[clipboard]
backend = auto
selection = clipboard
sleeptime = 1
historydays = 365
```

- `backend`: `gnome` (default), `auto`, `wayland`, `x11`, or `poll`.
  `auto` prefers Wayland with `wl-paste --watch`, then X11 with `clipnotify` and a reader,
  then live polling, then GNOME history. The selected backend is logged.
  Wayland watching needs the compositor's data-control protocol (KDE, Sway, Hyprland);
  GNOME/Mutter lacks it. `auto` probes for it at startup. In a Wayland session
  without it, `auto` uses GNOME Clipboard Indicator history when its file exists,
  otherwise live polling; XWayland `clipnotify` is not used there because it misses
  native Wayland copies.
- `selection`: `clipboard` (default), `primary` (select-to-copy), or `both`.
  GNOME history cannot distinguish selections and ignores this setting.
- `sleeptime`: positive interval in seconds, used only for live polling.
  GNOME retains `[gnomeclipindicator].sleeptime`.
- `historydays`: positive number of days to retain completed URLs (default `365`).
  Pending, running and failed entries are never pruned.

Event sources block while idle instead of polling the clock. Live polling uses
an interruptible event wait, not a busy loop. If an event watcher exits unexpectedly,
Cliptube logs the failure and switches to live polling. Clipboard text is read once
at startup; changes made while the service is stopped cannot otherwise be recovered.
Rapidly overwritten clipboard contents can still be missed by the compositor or
X11 reader; these backends do not promise a complete clipboard history.

### Durable history and recovery

`~/.config/cliptube.history` contains one JSON object per line, with URL, task type,
timestamps and `state`: `queued`, `running`, `done`, or `failed`.
All sources and selections share this ledger, suppressing clipboard re-assertions
and repeated copies. Writes are atomic and synchronized between workers.

- Success is recorded after yt-dlp exits, a BBC PVR is written, or a drop-mode job is published.
- BBC handling disabled by config records `done` with `outcome = disabled`,
  meaning deliberately skipped, not downloaded.
- `queued` and `running` records are retried on startup, including after a crash.
  Interrupted downloads retain their `running` state; yt-dlp can resume partial files.
- Failed tasks are logged at ERROR with their URL and exit code where available.
  They are not retried automatically or by re-copying. Stop Cliptube before manually
  removing a failed record to retry it.
- The old `cliptube.list` is imported as completed history and left untouched.
  Pending tasks in `pending_queue.json` take precedence over the old seen list
  during initial migration. That cache is removed only after the new ledger is persisted.
  Corrupt history aborts startup rather than discarding work.

Set `[bbc] enabled = false` to keep detecting BBC URLs without generating PVR files. These URLs will still be recorded in Cliptube's history as seen.

BBC programme URLs are recognized by their hostname and `/iplayer/` or `/sounds/` path. PVR generation supports the documented episode and series routes; an unrecognized route is logged instead of being passed to yt-dlp.

## NAS backend

Set `[youtube] mode = drop` on the desktop and mount the NAS queue at
`[youtube] queue_dir`. The client continues using its local history ledger: `done`
means the job was published, not that the backend downloaded it. BBC PVR handling
is unchanged. Failed publication is recorded in history and requires manual retry.

On the NAS, copy [configs/backend.cfg](./configs/backend.cfg) to
`/home/chris/druidshare/docker/cliptube/config/backend.cfg`, adjust paths and optionally set
both `ntfy_url` and `ntfy_topic`. Create the subscriptions file described below
before enabling the poller. The Compose mounts map the queue to `/queue`,
the media directory to `/downloads`, and config (including optional Netscape
cookies) to `/config`. Export cookies separately,
restrict their permissions, and set `cookies = /config/cookies.txt` when needed;
do not commit cookies. Optionally set `ytdlp_config = /config/yt-dlp.conf` for
additional yt-dlp options. Do not copy the existing browser-cookie setting into
the container: export cookies instead. The backend's output and cookie options
override settings in that file. Set PUID/PGID and host paths in
[docker-compose.yaml](./docker-compose.yaml) to match the NAS and provision
directories writable by that identity before starting:

```bash
docker compose build
docker compose up -d
docker compose logs -f cliptube-backend
```

From the desktop checkout, run `scripts/backend-logs.sh` to show the last
100 backend log lines over SSH and follow new ones. Press Ctrl-C to stop
viewing; the container keeps running. This requires SSH access to `nasmedia`
and permission to use Docker on the NAS.

The backend processes one `.txt` job at a time (a plain URL from the desktop or
JSON with subscription metadata), archives successful files in
`completed/`, and moves invalid or failed jobs to `error/`. To retry a failed
job, move it back into the queue. Downloads use `--windows-filenames`; configure
`video_output`, `playlist_output`, and `subscription_output` in the backend
config. The subscription default groups videos by upload date and channel:
`/downloads/Subscriptions/%(upload_date>%Y-%m-%d)s/%(channel)s/%(title)s.%(ext)s`.
The templates in the desktop config are examples; the backend reads `[backend]`
from its own config file. Existing video and playlist settings remain unchanged;
yt-dlp uses `NA` if upload date or channel metadata is unavailable.
They also use `--download-archive` at `[backend] download_archive` (default
`/config/yt-dlp-archive.txt`) and skip live and upcoming broadcasts with
`--match-filter "!is_live & !is_upcoming"`. The archive is shared across
video and playlist jobs: already archived videos will not be downloaded again
into a different output directory. Keep it on persistent storage.
The backend replaces any match filters supplied in the optional yt-dlp config.
Notifications are best effort after completion:
a notification failure is logged and does not repeat the download.

YouTube Music links are tagged as music by the desktop. For ordinary individual
YouTube videos, the NAS probes yt-dlp metadata before downloading and routes
Topic uploads, entries with both artist and track, and square Music-category
videos to audio extraction. A failed probe moves the job to `error/`; retry it
after resolving the error. Ordinary playlists are not probed and retain their
playlist behavior. `[backend] music_output` and `audio_format` configure music
files; extraction embeds metadata and artwork and uses Windows-safe filenames.
The same options under `[mediaserver]` control explicit Music links in desktop
local mode. Audio uses its own persistent `[backend] music_download_archive`
(default `/config/yt-dlp-music-archive.txt`), so a previously archived video can
also be downloaded as music without repeating subsequent audio downloads.

Run exactly one backend for each queue and one desktop instance per history file.
Publication uses a same-directory temporary file and rename, but SMB/NFS servers
and mount options vary: verify atomic rename and read/write permissions on the
actual share. A crash between publishing and recording history, or between a
download and archiving its job, can cause a retry. yt-dlp can recognize existing
files and resume partial downloads, but this does not guarantee exactly-once behavior.
`completed/`
and `error/` require manual retention/cleanup. Interrupted jobs remain in the
queue. The backend runs from `/downloads` so yt-dlp can write format-check
temporary files; the downloads mount must be writable by PUID/PGID. The UGREEN
DH4300 Plus uses 64-bit ARM; the Dockerfile also targets
AMD64 through multi-architecture base images. Build on each platform or use
Buildx with both `linux/arm64,linux/amd64`.

### YouTube subscriptions

The backend's `[subscriptions]` section is illustrated in
[configs/backend.cfg](./configs/backend.cfg); the desktop sample includes it
for reference, but the backend reads its own config file. Create
`/home/chris/druidshare/docker/cliptube/config/subscriptions.txt` with one `UC...` channel ID
per line; blank lines and `#` comments are ignored. Ensure the container user
can read that file and write its state and archive in `/config`. Set `enabled`
to `false` to disable polling; existing configs without this section stay disabled.

On the first poll, only entries published after `initial_since` are queued.
Thereafter `state_file` stores the latest timestamp, per-channel checkpoints,
channel names, and queued IDs, pruned after 90 days. Names come from successful
feeds; an unavailable channel may have no known name. Failed feeds are retried
independently. After three consecutive HTTP 404 responses a channel is listed
in the state file's `inactive_channels` and is no longer polled. Other failures
reset its 404 count and remain retryable. Inactive channels remain in
`subscriptions.txt`, and their names, when known, are in `channel_names`.
To reactivate a channel, stop the backend, remove its ID from
`inactive_channels` in the state file, and restart the backend. Its existing
checkpoint is retained. To add or remove a subscription, edit the channel
list; remove an inactive ID from state as well if it may be re-added later.
Stop the backend before editing the state file to avoid losing edits.
New channels start from the current global checkpoint. Deleting the state file
reapplies `initial_since`; keep the yt-dlp archive to avoid repeat downloads.
Polling happens immediately on startup, then every `poll_interval_seconds`.
Subscription downloads send a `subscription`-tagged ntfy notification titled
`New Subscription: <Channel> - <Title>`; already archived and filtered videos
do not send one.

Subscription videos are not probed for music by default. Set
`[subscriptions] classify_music = true` on the NAS to opt in; explicitly
music-tagged jobs are always extracted as audio. Music downloads send an ntfy
notification titled `Music Downloaded: <Artist> - <Title>`.

RSS feeds have a limited recent-entry window, so long outages or busy channels
can miss uploads. `skip_shorts` filters links containing `/shorts/`; YouTube
often uses `/watch` links even for Shorts, so this is not a complete Shorts
detector. Live/upcoming entries rejected by yt-dlp are not automatically
requeued when their status changes. Monitor logs for feed and download failures.

## Run Commands

Installed entry points:

- `cliptube` - clipboard watcher and local queue processor
- `cliptube-backend --config /config/backend.cfg` - NAS queue consumer

Run directly with uv:

```bash
uv run cliptube
```

BBC PVR files are written to `[bbc].pvrdir` (the default is `/mnt/nas/docker/get_iplayer/config/.get_iplayer/pvr`). Ownership is assigned by the mounted filesystem; confirm the get_iplayer container can read files with that ownership.

## Systemd User Services

Helper scripts are included:

- `scripts/install-cliptube.sh`

These scripts:

- copy service files to `~/.config/systemd/user`
- enable the relevant user service
- start the service immediately

Service templates are in:

- `configs/cliptube.service`

The service template's `WorkingDirectory` is set to `/home/chris/src/cliptube`.
This is specific to the maintainer's machine; update it to the repository checkout
path before installing the service elsewhere.

On SIGTERM/SIGINT, Cliptube stops accepting work, sends SIGTERM to each download's
dedicated process group, then SIGKILL after a two-second grace period if necessary.
This includes yt-dlp's ffmpeg children even if the yt-dlp process has already exited.
It does not wait for the queue to drain, and unfinished tasks are already durable.

The template uses `TimeoutStopSec=10` and `KillMode=control-group` as a backstop.
For an existing user unit, add these under `[Service]`, then run:

```bash
systemctl --user daemon-reload
systemctl --user restart cliptube.service
```

Cliptube does not modify your installed systemd unit. X11/Wayland sources also need
the session's `DISPLAY`/`WAYLAND_DISPLAY`, `XAUTHORITY` where applicable, and
`XDG_RUNTIME_DIR` in the user service environment. Import these from your desktop
session if your login setup does not already provide them.

## URL Detection Rules (Current)

The clipboard scanner currently accepts:

- `youtube.com/watch?...`
- `youtu.be/...`
- `youtube.com/shorts/...`
- `youtube.com/playlist?...`
- `music.youtube.com/watch?...`, `/playlist?...`, and `/browse/...` album links
- `bbc.co.uk/iplayer/episodes/...` and `bbc.co.uk/iplayer/episode/...`
- `bbc.co.uk/sounds/brand/...` and `bbc.co.uk/sounds/play/...`

For an individual video from a playlist, copy that video's URL. To download the
whole playlist, open the playlist page and copy its URL. A video URL may include
both `v=` and `list=` parameters; it is treated as an individual video.

## Testing And Linting

```bash
uv run ruff check .
uv run pytest
```

## Notes

- `cliptube` enforces a single running instance using `/tmp/cliptube.pid`.
