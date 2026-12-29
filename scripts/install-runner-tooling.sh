#!/usr/bin/env bash
# Install the runner toolchain so a runner account can run it but never change it.
# create-runner.sh and deploy-runners.sh both use this, so they build the same layout.
#
#   install-runner-tooling.sh <source-repo> <project-root> <runner-user>    (as root)
#   install-runner-tooling.sh --check <project-root> <runner-user>
#
# Layout:
#   <root>/                         root:<runner>  0750  the runner cannot add, rename or remove entries
#   <root>/{bin,lib,schemas,policies}/ root:<runner>  0750  files 0640, executables 0750
#   <root>/agent.env                root:<runner>  0640  (written by the caller)
#   <root>/{home,repo,worktrees,runs,queue,state}/  <runner>  0750  the only writable places
#   the parent of <root> must belong to root and must not be writable by other accounts
#
# TOOLING_OWNER and RUNNER_GROUP exist so the test suite can run this without root.
# Leave both unset on a real host.
set -euo pipefail

OWNER="${TOOLING_OWNER:-root}"
PROTECTED="bin lib schemas policies"
WRITABLE="home repo worktrees runs queue state"

die() { printf 'install-runner-tooling: %s\n' "$*" >&2; exit 1; }

check_layout() { # <root> <runner>
  local root="$1" runner="$2" failed=0 name path
  python3 - "$root" "$OWNER" "$runner" "$PROTECTED" "$WRITABLE" <<'PY' || failed=1
import os, pwd, stat, sys
root, owner, runner, protected, writable = sys.argv[1:6]
problems = []

def inspect(path, want, forbidden=0o022):
    try:
        st = os.lstat(path)
    except OSError:
        problems.append(path + ": missing")
        return
    if stat.S_ISLNK(st.st_mode):
        problems.append(path + ": is a symlink")
        return
    if st.st_uid != pwd.getpwnam(want).pw_uid:
        problems.append("%s: not owned by %s" % (path, want))
    if st.st_mode & forbidden:
        problems.append("%s: writable by %s (mode %o)" % (
            path, "group or others" if forbidden == 0o022 else "others", stat.S_IMODE(st.st_mode)))

# Whoever can write the parent can rename the whole project root away.
parent = os.path.dirname(os.path.abspath(root))
st = os.stat(parent)
if st.st_uid not in (0, pwd.getpwnam(owner).pw_uid) or (st.st_mode & 0o022 and not st.st_mode & stat.S_ISVTX):
    problems.append("%s: the parent directory is writable by accounts other than %s" % (parent, owner))
inspect(root, owner)
for name in protected.split():
    top = os.path.join(root, name)
    inspect(top, owner)
    for folder, dirs, files in os.walk(top):
        for entry in dirs + files:
            inspect(os.path.join(folder, entry), owner)
if os.path.lexists(os.path.join(root, "agent.env")):
    inspect(os.path.join(root, "agent.env"), owner)
for name in writable.split():
    # The runner's own directories: its group may write, other accounts may not.
    inspect(os.path.join(root, name), runner, forbidden=0o002)
for problem in problems:
    print("FAIL " + problem, file=sys.stderr)
sys.exit(1 if problems else 0)
PY
  # On the host, also ask the kernel: this catches ACLs that mode bits do not show.
  if [ "$(id -u)" -eq 0 ] && [ "$runner" != root ] && command -v runuser >/dev/null 2>&1; then
    for name in . $PROTECTED agent.env; do
      path="$root/$name"
      [ -e "$path" ] || continue
      if runuser -u "$runner" -- test -w "$path"; then
        printf 'FAIL %s: %s can write it\n' "$path" "$runner" >&2
        failed=1
      fi
    done
  fi
  [ "$failed" -eq 0 ] || return 1
  printf 'ok: %s tooling is read-only to %s\n' "$root" "$runner"
}

if [ "${1:-}" = "--check" ]; then
  [ "$#" -eq 3 ] || die "usage: --check <project-root> <runner-user>"
  check_layout "$2" "$3"
  exit $?
fi

[ "$#" -eq 3 ] || die "usage: <source-repo> <project-root> <runner-user>"
SOURCE="$1"
ROOT="${2%/}"
RUNNER="$3"
GROUP="${RUNNER_GROUP:-$RUNNER}"
[ -d "$SOURCE/runners/lib" ] || die "no runners/lib under $SOURCE"
[ -n "$ROOT" ] || die "refusing to install into /"

# A runner that once owned this tree could have planted links. Never install through one.
[ ! -L "$ROOT" ] || die "$ROOT is a symlink; inspect it and remove it first"
for name in $PROTECTED $WRITABLE agent.env; do
  [ ! -L "$ROOT/$name" ] || die "$ROOT/$name is a symlink; inspect it and remove it first"
done

# Lock the project root first, so nothing inside can be swapped while we install.
install -d -o "$OWNER" -g "$GROUP" -m 0750 "$ROOT"
for name in $PROTECTED; do
  install -d -o "$OWNER" -g "$GROUP" -m 0750 "$ROOT/$name"
  if [ -n "$(find "$ROOT/$name" -type l -print)" ]; then die "$ROOT/$name contains symlinks"; fi
  chown -R "$OWNER:$GROUP" "$ROOT/$name"
  chmod -R g-w,o-rwx "$ROOT/$name"
done
for name in $WRITABLE; do
  [ -d "$ROOT/$name" ] || install -d -o "$RUNNER" -g "$GROUP" -m 0750 "$ROOT/$name"
done

for f in agent-job agent-claude agent-codex agent-review queue-worker.sh; do
  install -o "$OWNER" -g "$GROUP" -m 0750 "$SOURCE/runners/$f" "$ROOT/bin/$f"
done
for f in "$SOURCE"/runners/lib/*.sh "$SOURCE"/runners/lib/*.py; do
  install -o "$OWNER" -g "$GROUP" -m 0640 "$f" "$ROOT/lib/$(basename "$f")"
done
for f in "$SOURCE"/schemas/*.json; do
  install -o "$OWNER" -g "$GROUP" -m 0640 "$f" "$ROOT/schemas/$(basename "$f")"
done
for f in policy.yaml scheduling.json; do
  install -o "$OWNER" -g "$GROUP" -m 0640 "$SOURCE/policies/$f" "$ROOT/policies/$f"
done

check_layout "$ROOT" "$RUNNER"
