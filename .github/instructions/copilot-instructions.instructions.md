# Licensing & Compliance Rules (GPL-3.0)

This project is licensed under the GNU General Public License v3.0 (see `LICENSE`). Whenever creating, modifying, or refactoring files in this repository, strictly follow these rules:

1. **Preserve Existing Notices:** Never delete, alter, or strip existing copyright headers, author attributions, or license notices from any file.
2. **Document Modifications (GPL-3.0 Section 5a):** Whenever you modify an existing file, add or update a prominent notice at the top of the file stating that the file was modified, along with today's date (e.g., `Modified by ccdale on YYYY-MM-DD`).
3. **Apply License Headers to New Files:** Whenever you create a new source code file, include a standard GPL-3.0 license header at the top with the current year and copyright notice (`ccdale`), referencing `LICENSE`.
4. **Dependency Compatibility:** Before suggesting or adding any new third-party packages with `uv add`, verify that their licenses are compatible with GPL-3.0 (e.g., MIT, BSD-2/3-Clause, Apache 2.0, ISC, or GPL-3.0). Do NOT introduce proprietary or GPL-3.0-incompatible dependencies.
5. **Keep License File Intact:** Never rename, move, or modify `LICENSE`.

## Cliptube Architecture
- Configuration lives in INI format (`configs/cliptube.cfg`, deployed to `~/.config/cliptube.cfg`).
- Durable deduplication and state history live in `~/.config/cliptube.history` (one JSON object per line).
- Follow `bbc_iplayer.md` conventions when structuring NAS Docker Compose services and `/mnt/nas/...` volume mappings.
