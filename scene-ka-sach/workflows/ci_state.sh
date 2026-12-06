#!/usr/bin/env bash
# Persist the SQLite DB + research dossiers + reports between GitHub Actions runs on the `ssk-state` branch.
# usage: ci_state.sh restore|save   (run from the repository root; state lives in .ssk-state/)
set -euo pipefail
DIR=.ssk-state
case "$1" in
  restore)
    if git fetch --depth=1 origin ssk-state 2>/dev/null; then
      git worktree add --detach "$DIR" FETCH_HEAD
    else
      git worktree add --detach "$DIR" HEAD
      (cd "$DIR" && git checkout -q --orphan ssk-state && git rm -rq --cached . && find . -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} +)
      printf 'data/output/\n*.db-wal\n*.db-shm\n' > "$DIR/.gitignore"
      echo "# SCENE KA SACH pipeline state (database, dossiers, reports). Managed by CI." > "$DIR/README.md"
    fi
    mkdir -p "$DIR/data"
    ;;
  save)
    python3 - "$DIR/ssk.db" <<'PY'
import sqlite3, sys, os
if os.path.exists(sys.argv[1]):
    c = sqlite3.connect(sys.argv[1]); c.execute("PRAGMA wal_checkpoint(TRUNCATE)"); c.close()
PY
    cd "$DIR"
    git config user.name "github-actions[bot]"
    git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
    git add -A
    git diff --cached --quiet || git commit -qm "state: $(date -u +%F' '%H:%M) UTC"
    for i in 1 2 3; do git push origin HEAD:refs/heads/ssk-state && break || sleep $((i * 5)); done
    ;;
esac
