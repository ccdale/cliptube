#!/bin/sh
# Copyright (C) 2026 ccdale
# Modified by ccdale on 2026-12-28.
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License, version 3 or later.
# This program is distributed WITHOUT ANY WARRANTY; see LICENSE for details.
set -eu
exec gosu "${PUID:-1000}:${PGID:-1000}" env "HOME=${HOME:-/config}" "$@"
