#!/bin/sh
# Copyright (C) 2026 ccdale
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License, version 3 or later.
# This program is distributed WITHOUT ANY WARRANTY; see LICENSE for details.
set -eu

if [ "$#" -ne 0 ]; then
    echo "Usage: $0" >&2
    exit 2
fi

exec ssh -T -o BatchMode=yes nasmedia \
    'cd /home/chris/druidshare/docker/cliptube && exec docker compose logs --tail=100 --follow cliptube-backend'
