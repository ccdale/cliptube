# Cliptube Update TODO

Cliptube's BBC URL handling and PVR-file generation are implemented. The
scheduled get_iplayer PVR run has been confirmed to pick up newly written files,
including with the NAS mount's assigned ownership. Future download organization
is tracked in `TODO.md`. See [bbc_iplayer.md](./bbc_iplayer.md) for the current
Compose setup and configuration.

## 1. Make BBC response configurable

- [x] Add a configuration option that enables or disables Cliptube's response to BBC iPlayer and BBC Sounds URLs.
- [x] When the option is disabled, leave BBC URLs unqueued; keep current YouTube handling unchanged.
- [x] Document the option, its default, and how to change it.
- [x] Add tests for both enabled and disabled behavior.

## 2. Generate get_iplayer PVR files

- [x] Replace the current BBC download response with generation of `get_iplayer` PVR files.
- [x] Use the parser in `pvr-maker.tmp.py` as a starting point; move the reusable function into Cliptube and remove the hardcoded test URLs and top-level test execution.
- [x] Extract the programme identifier/search string, media type (`tv` or `radio`), and whether the URL represents a series or episode.
- [x] Parse URL path segments without assuming a fixed PID length, while retaining explicit supported BBC route modes.
- [x] Generate recursive PVR entries for series and single-programme entries for episodes, following the examples below.
- [x] Keep the search string free of labels such as `Series 3`; the correct search string lets get_iplayer's history record episodes without excluding them by series number.
- [x] Add tests for all four example URL types, generated PVR contents, unsupported URLs, and search strings without `Series #` labels.
- [x] Write generated files directly to the configured `[bbc].pvrdir`, defaulting to `/mnt/nas/docker/get_iplayer/config/.get_iplayer/pvr`.
- [x] Keep that default in code while allowing `[bbc].pvrdir` in `~/.config/cliptube.cfg` to override it.
- [x] Verify get_iplayer can read files with mount-assigned ownership (currently observed as UID 1000, GID 10); do not call `os.chown()` from Cliptube.

The temporary `pvr-maker.tmp.py` prototype and its hardcoded import-time test run have been removed after integration.

## 3. Run PVR jobs in get_iplayer

- [x] Confirm the existing scheduled PVR run picks up files written directly to the mounted PVR directory without a separate trigger.
- [x] Verify the container can read PVR files with the NAS mount's assigned ownership.
- [x] No `incoming` directory, container-side watcher, or Compose change is needed for PVR-file import.

Invalid PVR files are intentionally handled manually: get_iplayer logs them, and the operator monitors the logs and removes or adjusts invalid files. Do not add automated validation or repair.
