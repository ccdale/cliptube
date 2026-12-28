<!-- Modified by ccdale on 2026-12-28. -->
# cliptube

Cliptube watches the desktop clipboard for media links. It can download YouTube
media locally or send jobs to a NAS backend; BBC links can be sent to
get_iplayer. The NAS backend can also queue new videos from channel RSS feeds.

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

## Contents

- [How it works](#how-it-works)
- [Requirements and installation](#requirements)
- [Desktop configuration](#configuration)
- [NAS deployment](#nas-deployment)
- [NAS backend and downloads](#nas-backend)
- [Subscription management](#youtube-subscriptions)
- [Operations and troubleshooting](#operations-and-troubleshooting)
- [Systemd user service](#systemd-user-services)
- [Supported URLs](#url-detection-rules-current)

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
- A working `yt-dlp` binary for desktop local mode; the NAS image includes its own
- For GNOME history: Clipboard Indicator history file at the configured path
- For X11/XFCE event watching: `clipnotify` and `xclip` (or `xsel`)
- For Wayland event watching: `wl-clipboard` (`wl-paste`); the compositor must support its watch protocol

## Install For Development

From this repository root:

```bash
uv sync
mkdir -p ~/.config
cp -n configs/cliptube.cfg ~/.config/cliptube.cfg
```

Edit `~/.config/cliptube.cfg` before starting the watcher. The sample defaults
to local mode; for NAS downloads set `[youtube] mode = drop` and set `queue_dir`
to the desktop's mount of the NAS queue. `cp -n` leaves an existing config alone.
Run `uv run cliptube` from the checkout to test it in the foreground; stop it
with Ctrl-C. Do not run it alongside the user service, since only one instance
should use the history file.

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

## NAS deployment

The examples below describe the current DH4300 Plus layout. Adapt paths, UID and
GID to your machine. The two host paths in each row refer to the **same share**;
the desktop path is not a path inside the NAS container.

| Purpose | Desktop mount | NAS host | Container |
|---|---|---|---|
| Project | `/mnt/nas/docker/cliptube` | `/home/chris/druidshare/docker/cliptube` | — |
| Queue | `/mnt/nas/youtube/queue` | `/home/chris/druidshare/youtube/queue` | `/queue` |
| Downloads | `/mnt/nas/youtube` | `/home/chris/druidshare/youtube` | `/downloads` |
| Music library | `/mnt/nas/Video/Music` | `/home/chris/druidshare/Video/Music` | `/music` |
| Backend config and state | `/mnt/nas/docker/cliptube/config` | `/home/chris/druidshare/docker/cliptube/config` | `/config` |

The Compose file is at the NAS project root, and its build context is the
`cliptube-backend/` subdirectory:

```text
docker/cliptube/
  docker-compose.yaml
  cliptube-backend/       # Dockerfile and application build files
  config/                 # backend.cfg, subscriptions and persistent state
youtube/
  queue/                  # incoming jobs, completed/ and error/
  Videos/
  Playlists/
  Subscriptions/
Video/
  Music/                  # existing music library, mounted separately
```

### First-time NAS setup

1. Mount the share on the desktop and create the project, config, build-context
   and queue directories. Make the queue and downloads writable by both the
   desktop user and the configured container PUID/PGID. Make config writable
   by the container user, and make the music library writable by that identity.
   Test the actual SMB/NFS mount, including atomic rename.
2. From the repository checkout on the desktop, populate the build context from
   a **committed** revision. This does not copy uncommitted changes:

   ```bash
   mkdir -p /mnt/nas/docker/cliptube/{cliptube-backend,config} /mnt/nas/youtube/queue
   git archive HEAD Dockerfile .dockerignore pyproject.toml README.md LICENSE src scripts/backend-entrypoint.sh |
     tar -xf - -C /mnt/nas/docker/cliptube/cliptube-backend
   ```

   Extracting over an existing context does not remove files deleted from the
   repository; inspect and remove obsolete build-context files when updating.

3. For a new installation, copy [docker-compose.yaml](./docker-compose.yaml) to
   the NAS project root and [configs/backend.cfg](./configs/backend.cfg) to its
   `config/` directory. Adjust their paths, PUID/PGID and settings. Do **not**
   overwrite an existing UGOS-managed Compose file or backend config.
4. Create `config/subscriptions.txt` before enabling subscriptions, or set
   `[subscriptions] enabled = false` in `backend.cfg`. If using cookies, export
   them separately as described below; never put them in the image build context.
5. On the NAS, register/import the Compose project in UGOS if required, then
   build and start the service using UGOS or the commands below. The Dockerfile
   uses multi-architecture base images for ARM64 and AMD64 and includes Python,
   uv, yt-dlp, ffmpeg and Deno. It is not a prebuilt multi-architecture image:
   build on the target architecture or use Buildx for both platforms.

   ```bash
   cd /home/chris/druidshare/docker/cliptube
   docker compose build cliptube-backend
   docker compose up -d cliptube-backend
   docker compose logs --tail=100 -f cliptube-backend
   ```

6. On the desktop set `[youtube] mode = drop` and
   `queue_dir = /mnt/nas/youtube/queue`, then start the clipboard watcher. Copy a
   supported YouTube URL and check both the desktop log and backend log. A job
   may be picked up quickly; look in `completed/` or `error/` if it is no longer
   visible in the queue root.

## NAS backend

Set `[youtube] mode = drop` on the desktop and mount the NAS queue at
`[youtube] queue_dir`. The client continues using its local history ledger: `done`
means the job was published, not that the backend downloaded it. BBC PVR handling
is unchanged. Failed publication is recorded in history and requires manual retry.

The Compose mounts map the queue to `/queue`, the video directory to
`/downloads`, the music library to `/music`, and config to `/config`. The
separate music mount avoids relying on host-absolute symlinks, which may point
outside the container. Export optional Netscape-format cookies
separately, restrict their permissions, and set `cookies = /config/cookies.txt`
when needed; do not commit cookies. Optionally set
`ytdlp_config = /config/yt-dlp.conf` for additional yt-dlp options. Do not copy
a desktop browser-cookie setting into the container: export cookies instead.
The backend's output and cookie options override settings in that file.

From the desktop checkout, run `scripts/backend-logs.sh` to show the last
100 backend log lines over SSH and follow new ones. Press Ctrl-C to stop
viewing; the container keeps running. This requires SSH access to `nasmedia`
and permission to use Docker on the NAS.

### Backend configuration reference

These settings belong in `[backend]` in the NAS `backend.cfg`; paths refer to
the container. See [configs/backend.cfg](./configs/backend.cfg) for templates.

| Setting | Purpose |
|---|---|
| `queue_dir` | Directory to scan for `.txt` jobs, normally `/queue`. |
| `video_output`, `playlist_output` | yt-dlp output templates for manual video and playlist jobs. |
| `subscription_output` | Output template for subscription videos. |
| `music_output`, `audio_format` | Audio output template and `opus`, `m4a` or `mp3` format. |
| `cookies` | Optional path to an exported Netscape-format cookies file. |
| `ytdlp_config` | Optional path to an additional yt-dlp configuration file. |
| `ytdlp` | yt-dlp executable; defaults to `yt-dlp`. |
| `poll_interval` | Seconds to wait between queue scans; default `5`. |
| `download_archive`, `music_download_archive` | Persistent video and audio archive paths. |
| `ntfy_url`, `ntfy_topic` | Server base URL and topic; set both or leave both empty. |

For example, `ntfy_url = https://ntfy.example.com` and
`ntfy_topic = cliptube` send notifications to that server's `cliptube` topic.
The server must be reachable from the container and accept posts without an
authentication header: the backend does not configure one. Treat a topic name
as discoverable, not as authentication, and avoid sending notifications to a
server or topic you do not trust.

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
per-channel initial cutoffs, channel names, and queued IDs. Queued IDs are
pruned after 90 days.
The poller rechecks unseen entries from the last 90 days so that videos arriving
late or sharing a timestamp are not skipped, without crossing a channel's
initial cutoff. Existing state without cutoffs is migrated at each channel's
current checkpoint; unseen entries at that exact timestamp can be queued, but
earlier entries are not backfilled. Names come from successful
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
Polling happens immediately on startup, then the backend waits
`poll_interval_seconds` after each poll completes before starting the next one.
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

### Adding and removing channels

Edit `/mnt/nas/docker/cliptube/config/subscriptions.txt` on the desktop, or
the corresponding file in the NAS project, with one channel ID per line:

```text
UCexampleChannelId # An optional name for humans
UCanotherChannelId
```

Replace these examples with real channel IDs. Use the `UC...` ID from a
channel's `youtube.com/channel/UC...` URL, not a handle such as `@name` or a
video ID. Blank lines, comments and duplicate IDs are ignored. Save the file
in full; the poller reads it afresh at the start of each poll, so no restart is
needed. Removing a line stops future polling, but does not delete already
queued jobs, downloaded files, the channel's checkpoint, or archive entries.
A poll already in progress may still process the old list.
Re-adding a channel with a retained checkpoint resumes from that checkpoint,
not the global checkpoint used for a channel without one.

The state file is `/mnt/nas/docker/cliptube/config/subscriptions_state.json`
with the sample mount and config. `channel_names` maps IDs to names from
successful feeds; `inactive_channels` lists IDs suspended after repeated 404s;
`channel_404_counts` records counts not yet at the threshold. Names are saved
after a poll cycle completes. An always-unavailable feed may have no known name;
Cliptube does not look it up separately. A channel can be in the input file and
inactive at the same time.

| Subscription setting | Purpose |
|---|---|
| `enabled` | Enable the background poller. |
| `channels_file`, `state_file` | Container paths for the channel list and persistent state. |
| `initial_since` | UTC ISO-8601 cutoff, used only when the state file does not exist. |
| `poll_interval_seconds` | Wait between completed polls; sample `1800`. |
| `skip_shorts` | Skip feed links containing `/shorts/`; not a complete Shorts detector. |
| `classify_music` | Opt into metadata-based music routing for subscriptions. |

## Operations and troubleshooting

### Monitor the services

On the desktop:

```bash
systemctl --user status cliptube.service
journalctl --user -u cliptube.service -f
./scripts/backend-logs.sh
```

The helper runs from the repository checkout and follows the NAS backend's
last 100 lines over SSH. On the NAS, run these from
`/home/chris/druidshare/docker/cliptube`:

```bash
docker compose ps
docker compose logs --tail=100 -f cliptube-backend
```

### Diagnose and retry

| Symptom | Check |
|---|---|
| Nothing is queued on the NAS | Check the desktop service log, clipboard source, drop mode, share mount and queue permissions. A desktop `done` history record only confirms publication. |
| A job remains in the queue | The backend handles one job at a time, in sorted filename order, not FIFO. Check the current download and container logs. |
| A job is in `error/` | Read the backend log for the failure, fix its cause (such as permissions, cookies or unavailable media), then move that specific `.txt` file back to the queue root. Check that the destination name does not already exist. |
| A completed job produced no new file | Check the yt-dlp archive, live/upcoming filter and logs. A completed queue job can have no new download if its video was already archived or filtered. |
| No subscription videos appear | Check `enabled`, the readable channel list, state checkpoints, inactive IDs and feed errors. The poller logs and retries an invalid or unreadable channel list without stopping manual downloads. New channels do not backfill before the global checkpoint. |
| Poller or container stops | Check logs for an invalid state file, bad config or storage errors. Correct the cause before restarting. |
| No notification | Check both ntfy settings, server reachability and backend logs. Notification failure does not retry the download. |
| `Permission denied` under `/downloads` | Check the NAS mount and PUID/PGID, including permission to create temporary files in `/downloads`. |
| Cannot create a music output directory | Check that `music_output` points under `/music`, that its NAS bind mount targets the intended library, and that PUID/PGID can write there. Host-absolute symlinks may not resolve in the container. |
| yt-dlp cache warning for `/.cache` | Check that the backend process has `HOME=/config` after dropping privileges and can write to `/config`. |

For example, after resolving an error, retry a particular job from the desktop:

```bash
mv -n /mnt/nas/youtube/queue/error/YOUR_JOB.txt /mnt/nas/youtube/queue/
```

Replace `YOUR_JOB.txt` with the actual filename. `-n` avoids overwriting an
existing queued file; check both locations afterward.

Queue files can contain URLs and subscription metadata; cookies, histories and
state can reveal account or viewing information. Anyone able to write to the
queue can submit jobs. Restrict access to the shared directories and ntfy topic,
and keep cookies, personal config and state out of version control.
`completed/` and `error/` are not automatically cleaned up.

### Update or restart the NAS backend

Back up persistent configuration, state, archives and cookies before changing
the installation; stop the backend first if a consistent snapshot is needed.
Do not replace them with sample files. To deploy a new
**committed** checkout, repeat the `git archive` command from first-time setup,
then on the NAS:

```bash
cd /home/chris/druidshare/docker/cliptube
docker compose build cliptube-backend
docker compose up -d --no-deps cliptube-backend
docker compose ps
docker compose logs --tail=100 -f cliptube-backend
```

For a configuration-only change, use `docker compose restart cliptube-backend`
instead. Use the UGOS controls where appropriate for the registered project.
Restarting interrupts an in-progress job; it remains in the queue for retry,
and yt-dlp may resume partial files. Verify logs after the restart. A subscription
list edit alone does not require a restart.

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
path before installing the service elsewhere. Check that `ExecStart` points to
your `uv` executable as well. Configure `~/.config/cliptube.cfg` first, then run
`scripts/install-cliptube.sh` from the checkout as your normal desktop user; it
installs, enables and immediately starts the service. Check it with
`systemctl --user status cliptube.service`. After changing the desktop config,
restart it with `systemctl --user restart cliptube.service`.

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
