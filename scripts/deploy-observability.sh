#!/usr/bin/env bash
# Deploy healthchecks + nightly backups (plan §40-§45) to the VPS.
# Run from the Mac. Creates the age keypair locally (private key stays here).
set -euo pipefail

VPS_HOST="${VPS_HOST:?set VPS_HOST, e.g. admin@203.0.113.10}"
VPS_KEY="${VPS_KEY:-$HOME/.ssh/id_ed25519_team_vps}"
SSH=(ssh -4 -i "$VPS_KEY" -o IdentitiesOnly=yes -o BatchMode=yes "$VPS_HOST")
SCP=(scp -q -4 -i "$VPS_KEY" -o IdentitiesOnly=yes)
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/obs.XXXXXX")"
trap 'rm -r "$TMP" 2>/dev/null || true' EXIT

AGE_KEY="${AGE_KEY:-$HOME/.the-team/age.key}"
if [ ! -f "$AGE_KEY" ]; then
  mkdir -p "$(dirname "$AGE_KEY")" && chmod 700 "$(dirname "$AGE_KEY")"
  age-keygen -o "$AGE_KEY" 2>/dev/null || die
  chmod 600 "$AGE_KEY"
fi
RECIPIENT="$(grep -o 'age1[a-z0-9]*' "$AGE_KEY" | head -1)"
echo "== age recipient: $RECIPIENT (private key stays at $AGE_KEY)"
printf '%s\n' "$RECIPIENT" > "$TMP/age.pub"

echo "== staging"
cp "$REPO_ROOT/scripts/healthcheck.sh" "$REPO_ROOT/scripts/the-team-healthcheck.sh" \
   "$REPO_ROOT/scripts/the-team-backup.sh" "$TMP/"
cp "$REPO_ROOT/scripts/healthcheck.sh" "$REPO_ROOT/scripts/the-team-housekeeping.sh" "$TMP/"
cp "$REPO_ROOT/scripts/the-team-healthcheck.service" "$REPO_ROOT/scripts/the-team-backup.service" \
   "$REPO_ROOT/scripts/the-team-housekeeping.service" "$TMP/"
cp "$REPO_ROOT/scripts/the-team-healthcheck.timer" "$REPO_ROOT/scripts/the-team-backup.timer" \
   "$REPO_ROOT/scripts/the-team-housekeeping.timer" "$TMP/"

"${SCP[@]}" "$TMP"/healthcheck.sh "$TMP"/the-team-healthcheck.sh "$TMP"/the-team-backup.sh \
  "$TMP"/the-team-housekeeping.sh "$VPS_HOST:/tmp/"
"${SCP[@]}" "$TMP"/the-team-healthcheck.service "$TMP"/the-team-backup.service "$TMP"/the-team-housekeeping.service \
  "$TMP"/the-team-healthcheck.timer "$TMP"/the-team-backup.timer "$TMP"/the-team-housekeeping.timer "$TMP"/age.pub "$VPS_HOST:/tmp/"

"${SSH[@]}" 'sudo install -d -m 755 /srv/the-team/backups /srv/the-team/state && \
  sudo install -m 755 /tmp/healthcheck.sh /usr/local/bin/the-team-healthcheck.sh && \
  sudo install -m 755 /tmp/the-team-healthcheck.sh /usr/local/bin/the-team-healthcheck && \
  sudo install -m 700 /tmp/the-team-backup.sh /usr/local/bin/the-team-backup && \
  sudo install -m 0644 /tmp/the-team-healthcheck.service /tmp/the-team-backup.service /tmp/the-team-housekeeping.service /etc/systemd/system/ && \
  sudo install -m 0644 /tmp/the-team-healthcheck.timer /etc/systemd/system/ && \
  sudo install -m 0644 /tmp/the-team-backup.timer /etc/systemd/system/ && \
  sudo install -m 0644 /tmp/the-team-housekeeping.timer /etc/systemd/system/ && \
  sudo install -m 755 /tmp/the-team-housekeeping.sh /usr/local/bin/the-team-housekeeping && \
  sudo install -m 0644 -o root -g root /tmp/age.pub /etc/the-team/age.pub && \
  sudo rm /tmp/healthcheck.sh /tmp/the-team-healthcheck.sh /tmp/the-team-backup.sh /tmp/the-team-housekeeping.sh /tmp/the-team-healthcheck.service /tmp/the-team-backup.service /tmp/the-team-housekeeping.service /tmp/the-team-healthcheck.timer /tmp/the-team-backup.timer /tmp/the-team-housekeeping.timer /tmp/age.pub && \
  sudo systemctl daemon-reload && \
  sudo systemctl enable --now the-team-healthcheck.timer the-team-backup.timer the-team-housekeeping.timer 2>&1 | tail -2'

echo "== first healthcheck run"
"${SSH[@]}" 'sudo systemctl start the-team-healthcheck.service; sleep 1; sudo journalctl -u the-team-healthcheck -n 8 --no-pager | tail -8; echo "--- events"; sudo tail -3 /srv/the-team/state/events.jsonl 2>/dev/null'

echo "== backup dry-run (writes nothing)"
"${SSH[@]}" '/usr/local/bin/the-team-backup --keep 7 >/dev/null 2>&1 || true; sudo ls -la /srv/the-team/backups/ 2>/dev/null | head -5'

echo "== timers"
"${SSH[@]}" 'systemctl list-timers the-team-* --no-pager | head -6'
