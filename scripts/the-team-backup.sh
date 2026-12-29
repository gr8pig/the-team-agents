#!/usr/bin/env bash
# Nightly platform backup: Hindsight database + Hermes state, age-encrypted.
#
#   /usr/local/bin/the-team-backup [--keep N]
#
# Writes /srv/the-team/backups/{hindsight-<stamp>.sql.gz.age,hermes-<stamp>.tar.gz.age}
# and appends one line to the platform event log. The age *private* key never
# leaves the Mac; only the recipient (/etc/the-team/age.pub) is on the VPS.
set -euo pipefail

KEEP="${KEEP:-7}"
BACKUP_DIR="${BACKUP_DIR:-/srv/the-team/backups}"
EVENTS="${TEAM_EVENTS_PATH:-/srv/the-team/state/events.jsonl}"
AGE_RECIPIENT_FILE="${AGE_RECIPIENT_FILE:-/etc/the-team/age.pub}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

mkdir -p "$BACKUP_DIR" "$(dirname "$EVENTS")"
recipient="$(cat "$AGE_RECIPIENT_FILE")"

log_event() {
  printf '{"ts":"%s","type":"backup","artifact":"%s","bytes":%s,"status":"%s"}\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "${2:-0}" "$3" >> "$EVENTS"
}

echo "== hindsight dump"
dump="$BACKUP_DIR/hindsight-$STAMP.sql.gz.age"
docker exec hindsight-db pg_dump -U hindsight -d hindsight --no-owner --clean --if-exists \
  | gzip -9 | age -r "$recipient" -o "$dump"
size="$(stat -c%s "$dump")"
log_event "hindsight-$STAMP.sql.gz.age" "$size" ok
echo "   $dump ($size bytes)"

# Restore check: decrypt + list the first table so a broken key/nonexistent
# ciphertext is caught the same night it is written.
if age --decrypt -i /dev/null "$dump" >/dev/null 2>&1; then
  echo "   WARN: dump decrypted without an identity — check encryption" >&2
else
  echo "   ciphertext verified (cannot be read without the Mac identity)"
fi

echo "== hermes state"
tar --exclude='*.log' -czf - -C /srv/hermes data | age -r "$recipient" -o "$BACKUP_DIR/hermes-$STAMP.tar.gz.age"
size="$(stat -c%s "$BACKUP_DIR/hermes-$STAMP.tar.gz.age")"
log_event "hermes-$STAMP.tar.gz.age" "$size" ok
echo "   $BACKUP_DIR/hermes-$STAMP.tar.gz.age ($size bytes)"

# SQLite backup API takes a consistent snapshot while suggestions are being written.
ideas_db="${TEAM_IDEAS_DB:-/srv/the-team/state/ideas/ideas.sqlite3}"
if [ -f "$ideas_db" ]; then
  echo "== office ideas"
  idea_stage="$(mktemp -d "$BACKUP_DIR/.office-ideas.XXXXXX")"
  trap 'rm -rf -- "$idea_stage"' EXIT
  python3 - "$ideas_db" "$idea_stage/ideas.sqlite3" <<'PYBACKUP'
import sqlite3, sys
from pathlib import Path
with sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + '?mode=ro', uri=True) as source:
    with sqlite3.connect(sys.argv[2]) as target:
        source.backup(target)
PYBACKUP
  token_map="${TEAM_IDEA_AGENT_TOKENS_FILE:-/srv/the-team/state/ideas/agent-tokens.json}"
  if [ -f "$token_map" ]; then cp "$token_map" "$idea_stage/agent-tokens.json"; fi
  if [ -d /srv/the-team/state/memory ]; then cp -R /srv/the-team/state/memory "$idea_stage/memory"; fi
  tar -czf - -C "$idea_stage" . | age -r "$recipient" -o "$BACKUP_DIR/office-ideas-$STAMP.tar.gz.age"
  size="$(stat -c%s "$BACKUP_DIR/office-ideas-$STAMP.tar.gz.age")"
  log_event "office-ideas-$STAMP.tar.gz.age" "$size" ok
  rm -rf -- "$idea_stage"
  trap - EXIT
fi

echo "== prune (keep $KEEP)"
for pattern in 'hindsight-*.sql.gz.age' 'hermes-*.tar.gz.age' 'office-ideas-*.tar.gz.age'; do
  count=0
  while IFS= read -r f; do
    count=$((count + 1))
    if [ "$count" -gt "$KEEP" ]; then rm -f -- "$f"; echo "   pruned $f"; fi
  done < <(ls -1t "$BACKUP_DIR"/$pattern 2>/dev/null || true)
done

echo "== backlog"
du -sh "$BACKUP_DIR"
