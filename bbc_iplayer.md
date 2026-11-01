# BBC iPlayer and Sounds integration

Cliptube turns supported BBC iPlayer and BBC Sounds URLs into get_iplayer PVR
files. It writes them directly into the PVR directory shared with the
get_iplayer container. The scheduled get_iplayer PVR run has been confirmed to
pick up these files; no incoming directory or separate trigger is needed.

## Cliptube configuration

Add or update the `[bbc]` section in `~/.config/cliptube.cfg`:

```ini
[bbc]
enabled = true
pvrdir = /mnt/nas/docker/get_iplayer/config/.get_iplayer/pvr
```

`enabled` defaults to `true`. Set it to `false` to record BBC URLs in Cliptube's
history without generating PVR files. The default `pvrdir` is shown above and
can be overridden for a different NAS mount.

Cliptube does not change file ownership. The mounted filesystem determines the
resulting owner and group; verify that the get_iplayer container can read the
generated files. Invalid PVR files are handled manually: monitor get_iplayer's
logs and remove or adjust invalid files.

## Docker Compose

Example Compose service for get_iplayer. The config volume maps the host
directory containing `.get_iplayer/pvr` to `/config`, matching the container's
PVR location. Adjust host paths, timezone, ports, and image as needed. The
downloads mount shown here follows the existing setup.

```yaml
services:
  get_iplayer:
    image: ghcr.io/thespad/get_iplayer:latest
    container_name: get_iplayer
    environment:
      - PUID=1000
      - PGID=1000
      - TZ=Europe/London
      - INCLUDERADIO=true
    volumes:
      - /mnt/nas/docker/get_iplayer/config:/config
      - /home/chris/druidshare/iplayer:/downloads
    ports:
      - "1935:1935"
    restart: unless-stopped
    # Keep WebPVR running and perform the scheduled PVR run every 12 hours.
    entrypoint: >
      sh -c "
      (
        echo 'Waiting 60 seconds for container initialization to settle...'
        sleep 60
        while true; do
          if [ -f /app/get_iplayer/get_iplayer ]; then
            echo '=== Starting Automated Background PVR Run ==='
            su abc -s /bin/sh -c 'perl /app/get_iplayer/get_iplayer --pvr'
          fi
          sleep 43200
        done
      ) &
      exec /init"
```

The host-side PVR directory must be shared with the container's `/config`
directory:

```text
Host:      /mnt/nas/docker/get_iplayer/config/.get_iplayer/pvr
Container: /config/.get_iplayer/pvr
```

## Supported URL examples

| Kind | Example | Generated PVR fields |
|---|---|---|
| TV series | `https://www.bbc.co.uk/iplayer/episodes/p09fs2qh/time?seriesId=p09fs2qh-structural-3-m00316gj` | `pid p09fs2qh`, `pidrecursive 1`, `type tv` |
| TV episode | `https://www.bbc.co.uk/iplayer/episode/m00316gl/time-series-3-episode-1` | `pid m00316gl`, `type tv` |
| Radio series | `https://www.bbc.co.uk/sounds/brand/m0024fk6` | `pid m0024fk6`, `pidrecursive 1`, `type radio` |
| Radio episode | `https://www.bbc.co.uk/sounds/play/m0030x8z` | `pid m0030x8z`, `type radio` |

Series searches intentionally do not add a `Series #` label. get_iplayer's
recording history can then match every episode for the programme.
