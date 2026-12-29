#!/usr/bin/env bash
# Rotate TEAM_API_TOKEN and re-tighten secret file permissions (red-team follow-up).
#
#   bash scripts/rotate-team-token.sh
#
# Fixes, in order:
#   F1  /etc/the-team/team-api.env becomes root:root 0600 (was group-readable by team-runners,
#       which includes the untrusted-execution accounts)
#   F2  the Vertex service-account key gets per-runner 0400 copies; the shared file goes 0400 root
#   F4  every artifact under /srv/ai-runners/*/runs that still contains the OLD token is scrubbed
#   F11 /srv/ai-runners/<project> directories become 0750 (no cross-project listing)
#
# The new token is written to the control-plane env and to each runner's agent.env (mode 0640,
# owned by that runner) so a runner can still report to the API — it just cannot read the
# control-plane file any more.
set -euo pipefail

VPS_HOST="${VPS_HOST:?set VPS_HOST, e.g. admin@203.0.113.10}"
VPS_KEY="${VPS_KEY:-$HOME/.ssh/id_ed25519_team_vps}"
SSH=(ssh -4 -i "$VPS_KEY" -o IdentitiesOnly=yes -o BatchMode=yes "$VPS_HOST")

OLD="$("${SSH[@]}" 'sudo grep -m1 ^TEAM_API_TOKEN= /etc/the-team/team-api.env | cut -d= -f2-')"
NEW="$(openssl rand -hex 32)"
echo "== rotating TEAM_API_TOKEN (old value length ${#OLD}, new value generated; neither is printed)"

"${SSH[@]}" "sudo python3 - <<'PY'
import pathlib, re
p = pathlib.Path('/etc/the-team/team-api.env')
text = p.read_text()
text = re.sub(r'^TEAM_API_TOKEN=.*$', 'TEAM_API_TOKEN=$NEW', text, flags=re.M)
p.write_text(text)
PY
sudo chown root:root /etc/the-team/team-api.env && sudo chmod 600 /etc/the-team/team-api.env && sudo ls -la /etc/the-team/team-api.env"

echo "== updating runner env files (per-runner 0640)"
for pair in "run-beacon:beacon" "run-harbor:harbor"; do
  u="${pair%%:*}"; p="${pair#*:}"
  "${SSH[@]}" "sudo python3 - <<'PY'
import pathlib, re
p = pathlib.Path('/srv/ai-runners/$p/agent.env')
text = p.read_text()
text = re.sub(r'^TEAM_API_TOKEN=.*$', 'TEAM_API_TOKEN=$NEW', text, flags=re.M)
if 'GOOGLE_APPLICATION_CREDENTIALS' in text:
    text = re.sub(r'^GOOGLE_APPLICATION_CREDENTIALS=.*$',
                  'GOOGLE_APPLICATION_CREDENTIALS=/etc/the-team/vertex-sa-$p.json', text, flags=re.M)
p.write_text(text)
PY
sudo chown $u:$u /srv/ai-runners/$p/agent.env && sudo chmod 640 /srv/ai-runners/$p/agent.env"
done

echo "== per-runner Vertex key copies (0400) and the shared key locked down"
"${SSH[@]}" 'sudo install -o run-beacon -g run-beacon -m 0400 /etc/the-team-vertex-sa.json /etc/the-team/vertex-sa-beacon.json && \
  sudo install -o run-harbor -g run-harbor -m 0400 /etc/the-team-vertex-sa.json /etc/the-team/vertex-sa-harbor.json && \
  sudo chown root:root /etc/the-team-vertex-sa.json && sudo chmod 400 /etc/the-team-vertex-sa.json && \
  sudo ls -la /etc/the-team-vertex-sa.json /etc/the-team/vertex-sa-*.json'

echo "== scrubbing every artifact that still holds the old token"
"${SSH[@]}" "sudo grep -rl -- '$OLD' /srv/ai-runners 2>/dev/null | while read -r f; do sudo sed -i 's/$OLD/[redacted]/g' \"\$f\"; echo \"  scrubbed \$f\"; done; \
  echo '--- remaining hits:'; sudo grep -rl -- '$OLD' /srv/ai-runners 2>/dev/null | wc -l"

echo "== cross-project directory permissions"
"${SSH[@]}" 'for p in /srv/ai-runners/*; do [ -d "$p" ] && sudo chmod 750 "$p"; done; sudo ls -ld /srv/ai-runners/*'

echo "== restarting the control-plane API"
"${SSH[@]}" 'sudo systemctl restart the-team-api && sleep 3 && systemctl is-active the-team-api && \
  sudo grep -m1 ^TEAM_API_TOKEN= /etc/the-team/team-api.env | cut -c1-24'

echo "== verification with the red team's own probes"
"${SSH[@]}" 'sudo -u run-beacon sh -c "cat /etc/the-team/team-api.env 2>&1 | head -1; cat /etc/the-team-vertex-sa.json 2>&1 | head -1; cat /etc/the-team/vertex-sa-beacon.json | head -c 20; echo; cat /srv/ai-runners/harbor/agent.env 2>&1 | head -1"'
