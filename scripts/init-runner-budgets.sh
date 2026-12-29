#!/usr/bin/env bash
# Run as root on the VPS, with the repository/staged source as the first argument.
# Preserves owner-selected policy and the ledger on every subsequent deployment.
set -euo pipefail
SOURCE="${1:?usage: init-runner-budgets.sh <source-root>}"
BUDGET_ROOT="${TEAM_BUDGET_ROOT:-/srv/the-team/state/budgets}"
groupadd -f team-runners
install -d -o root -g root -m 0755 "$BUDGET_ROOT"
install -d -o root -g team-runners -m 2770 "$BUDGET_ROOT/usage"
if [ ! -f "$BUDGET_ROOT/config.json" ]; then
  install -o root -g root -m 0644 "$SOURCE/policies/budgets.json" "$BUDGET_ROOT/config.json"
fi
install -o root -g root -m 0644 "$SOURCE/policies/pricing.json" "$BUDGET_ROOT/pricing.json"
if [ ! -f "$BUDGET_ROOT/usage/ledger.json" ]; then
  printf '{"version":1,"entries":{}}\n' > "$BUDGET_ROOT/usage/ledger.json"
fi
touch "$BUDGET_ROOT/usage/ledger.json.lock"
chown root:team-runners "$BUDGET_ROOT/usage/ledger.json" "$BUDGET_ROOT/usage/ledger.json.lock"
chmod 0660 "$BUDGET_ROOT/usage/ledger.json" "$BUDGET_ROOT/usage/ledger.json.lock"
