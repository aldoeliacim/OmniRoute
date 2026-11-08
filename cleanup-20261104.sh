#!/usr/bin/env bash
# OmniRoute local cleanup 2026-11-04: remove worktrees/branches whose work is merged upstream or
# superseded, PRESERVING every tip (and any uncommitted state) under refs/preserve/* first.
set -uo pipefail
REPO=/home/hal/projects/OmniRoute
WT=$REPO/.claude/worktrees
LOG=/home/hal/.hermes/cache/scratch/omniroute-cleanup-20261104.log
exec > >(tee -a "$LOG") 2>&1
cd "$REPO"

REMOVE_WT=(base-lan-20261102 up-backup-20261102 up-codexwire-20261102 up-lossless-20261102 up-safety-20261102
           up-safetyban-20261102 upstream-pr17114-20261101 safety-stop-terminal-20261101
           request-integrity-recovery up-deps-20261102)
KEEP_BR=(live/v3.8.53-candidate live/v3.8.53-candidate2 fix/local-only-lan-behind-trusted-proxy
         fix/search-configured-searxng-primary fix/gpt-6-1-sol-reasoning-safety-block
         fix/livezone-empty-messages-safety-block
         fix/public-stream-error-codes fix/safety-refusal-refresh-guard fix/muse-entitlement-errors
         fix/terminal-local-pressure fix/request-integrity-recovery fix/sse-pressure-fidelity
         fix/safety-stop-terminal-20261101)

for name in "${REMOVE_WT[@]}"; do
  w=$WT/$name
  [ -d "$w" ] || { echo "skip $name (absent)"; continue; }
  head=$(git -C "$w" rev-parse HEAD)
  if [ -n "$(git -C "$w" status --porcelain --untracked-files=normal)" ]; then
    # Commit the dirty state into a preserve ref via a temp index; the worktree is untouched.
    idx=$(mktemp); GIT_INDEX_FILE=$idx git -C "$w" read-tree HEAD
    GIT_INDEX_FILE=$idx git -C "$w" add -A
    tree=$(GIT_INDEX_FILE=$idx git -C "$w" write-tree); rm -f "$idx"
    c=$(git -C "$w" commit-tree "$tree" -p "$head" -m "preserve: dirty state of worktree $name before cleanup")
    git update-ref "refs/preserve/worktrees/$name-20261104" "$c"; echo "preserved dirty $name -> ${c:0:10}"
  else
    git update-ref "refs/preserve/worktrees/$name-20261104" "$head"; echo "preserved clean $name -> ${head:0:10}"
  fi
  if git worktree remove --force "$w"; then echo "removed worktree $name"; else echo "FAILED to remove $name"; fi
done
git worktree prune -v

for b in $(git for-each-ref --format='%(refname:short)' refs/heads); do
  keep=0; for k in "${KEEP_BR[@]}"; do [ "$b" = "$k" ] && keep=1; done
  [ "$(git rev-parse --abbrev-ref HEAD)" = "$b" ] && keep=1
  git worktree list --porcelain | grep -qx "branch refs/heads/$b" && keep=1
  [ $keep = 1 ] && { echo "keep $b"; continue; }
  tip=$(git rev-parse "refs/heads/$b")
  git update-ref "refs/preserve/branches/$b" "$tip"
  git branch -D "$b" >/dev/null && echo "deleted $b (preserved refs/preserve/branches/$b ${tip:0:10})"
done
echo "worktrees: $(git worktree list | wc -l); branches: $(git for-each-ref refs/heads | wc -l); preserve refs: $(git for-each-ref refs/preserve | wc -l)"
