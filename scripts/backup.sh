#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
umask 077
mkdir -p backups
stamp=$(date +%Y%m%d-%H%M%S)
tmp="backups/mundo-os-$stamp.dump.tmp"
trap 'rm -f "$tmp"' EXIT HUP INT TERM
docker compose exec -T db pg_dump -U mundo_os -d mundo_os -Fc > "$tmp"
test -s "$tmp"
docker compose exec -T db pg_restore --list < "$tmp" >/dev/null
mv "$tmp" "backups/mundo-os-$stamp.dump"
echo "Backup validado: backups/mundo-os-$stamp.dump"
