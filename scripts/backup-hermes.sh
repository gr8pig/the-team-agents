#!/usr/bin/env bash
# backup-hermes.sh — tar+age backup of /srv/hermes/data and /srv/hindsight with a restic note.
#
#   backup-hermes.sh [--out DIR] [--keep N] [--dry-run]
#
# Env: AGE_RECIPIENT (age public key) or AGE_RECIPIENT_FILE (default /etc/the-team/age.pub),
#      BACKUP_DIR (default /srv/the-team/backups), RESTIC_REPOSITORY (optional).
# Only archives matching hermes-*.tar.gz.age inside BACKUP_DIR are ever pruned.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -f "$SCRIPT_DIR/../runners/lib/common.sh" ]; then
  # shellcheck source=../runners/lib/common.sh
  . "$SCRIPT_DIR/../runners/lib/common.sh"
else
  log() { printf '%s [backup-hermes] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2; }
  warn() { log "WARN: $*"; }
  die() { log "ERROR: $*"; exit "${2:-1}"; }
  have_cmd() { command -v "$1" >/dev/null 2>&1; }
  need_cmd() { have_cmd "$1" || die "missing required command: $1"; }
fi
AGENT_LOG_TAG=backup-hermes

BACKUP_DIR="${BACKUP_DIR:-/srv/the-team/backups}"
KEEP="${KEEP:-7}"
DRY_RUN=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --out) BACKUP_DIR="${2:-}"; shift 2 ;;
    --keep) KEEP="${2:-7}"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h | --help)
      sed -n '2,9p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//' >&2
      exit 0
      ;;
    *) die "unknown argument: $1" 2 ;;
  esac
done
case "$KEEP" in '' | *[!0-9]*) KEEP=7 ;; esac

recipient="${AGE_RECIPIENT:-}"
recipient_file="${AGE_RECIPIENT_FILE:-/etc/the-team/age.pub}"
if [ -z "$recipient" ] && [ -f "$recipient_file" ]; then
  recipient="$(tr -d '\n' <"$recipient_file")"
fi
if [ -z "$recipient" ]; then
  die "no age recipient: set AGE_RECIPIENT or create $recipient_file (age-keygen -o /etc/the-team/age.key)" 1
fi

SOURCES="/srv/hermes/data /srv/hindsight"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
archive="$BACKUP_DIR/hermes-$stamp.tar.gz.age"
note="$BACKUP_DIR/hermes-$stamp.restic-note.txt"

if [ "$DRY_RUN" -eq 1 ]; then
  log "dry-run: would tar $SOURCES | age -r <recipient> -o $archive"
  for src in $SOURCES; do
    if [ ! -e "$src" ]; then warn "dry-run: source $src does not exist and would fail the real run"; fi
  done
  log "dry-run: would write $note and keep the newest $KEEP archives in $BACKUP_DIR"
  exit 0
fi

need_cmd tar
need_cmd age
for src in $SOURCES; do
  if [ ! -e "$src" ]; then die "missing backup source: $src" 1; fi
done
mkdir -p "$BACKUP_DIR"
free_gb="$(df -Pk "$BACKUP_DIR" | awk 'NR==2 {printf "%d", $4/1048576}')"
if [ "${free_gb:-0}" -lt 20 ]; then
  warn "only ${free_gb}GB free on the backup volume"
fi

log "creating $archive"
# shellcheck disable=SC2086
tar -czf - -C / $SOURCES | age -r "$recipient" -o "$archive"
size="$(wc -c <"$archive" | tr -d ' ')"
sha="$(sha256sum "$archive" 2>/dev/null || shasum -a 256 "$archive")"
sha="${sha%% *}"

cat >"$note" <<EOF
archive: $archive
created: $stamp
bytes: $size
sha256: $sha
sources: $SOURCES
recipient: $recipient

restore (host):
  age -d -i /etc/the-team/age.key $archive | tar -xzf - -C /

restic note:
  # the age envelope above is the authoritative backup; when a restic repository is
  # configured the envelope is also snapshotted for off-host retention:
  restic snapshots --tag hermes-backup
  restic restore latest --target /srv/restore --tag hermes-backup
EOF

if [ -n "${RESTIC_REPOSITORY:-}" ] && have_cmd restic; then
  log "restic backup -> $RESTIC_REPOSITORY"
  restic backup --tag hermes-backup --host "$(hostname)" "$archive" >>"$note" 2>&1 ||
    warn "restic backup failed (the age archive is still valid)"
else
  log "RESTIC_REPOSITORY not set — restic note written to $note"
fi

# ------------------------------------------------------------------- retention
kept=0
for f in $(ls -1t "$BACKUP_DIR"/hermes-*.tar.gz.age 2>/dev/null); do
  kept=$((kept + 1))
  if [ "$kept" -gt "$KEEP" ]; then
    log "pruning old archive $f"
    rm -f -- "$f"
  fi
done

log "backup complete: $archive ($size bytes, sha256 $sha)"
printf '{"backup":"%s","bytes":%s,"sha256":"%s","note":"%s","kept":%s}\n' \
  "$archive" "$size" "$sha" "$note" "$KEEP"
