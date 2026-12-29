#!/usr/bin/env bash
set -Eeuo pipefail
for file in squid.conf blocked-cidrs.txt; do
  podman exec "$1" cat "/etc/squid/$file" | cmp -s - "$2/$file"
done
