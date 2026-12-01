#!/bin/bash
# End of a cloud run: save state (with history) and the shelf (latest only) to their branches.
cd "$(dirname "$0")/.." || exit 1
export GIT_AUTHOR_NAME="Daily Paper" GIT_AUTHOR_EMAIL="paper@localhost" GIT_COMMITTER_NAME="Daily Paper" GIT_COMMITTER_EMAIL="paper@localhost"

commit_files() {  # commit_files <branch> <keep-history: yes|no> <path-in-branch=local-file>...
  local branch=$1 history=$2; shift 2
  local idx; idx=$(mktemp); rm -f "$idx"
  for pair in "$@"; do
    local name=${pair%%=*} file=${pair#*=}
    [ -f "$file" ] || continue
    GIT_INDEX_FILE=$idx git update-index --add --cacheinfo 100644,"$(git hash-object -w "$file")","$name"
  done
  local tree; tree=$(GIT_INDEX_FILE=$idx git write-tree); rm -f "$idx"
  local parent=""
  [ "$history" = yes ] && parent=$(git rev-parse -q --verify "origin/$branch" 2>/dev/null)
  local commit; commit=$(git commit-tree "$tree" ${parent:+-p "$parent"} -m "Paper run $(date -u +%FT%TZ)")
  git push -q --force origin "$commit:refs/heads/$branch" && echo "saved $branch"
}

state=()
for f in seen.json editor/history.jsonl editor/ratings.jsonl editor/reading.json editor/classifieds.json editor/issues/*.json; do state+=("$f=$f"); done
commit_files claude/paper-state yes "${state[@]}"

shelf=()
for f in shelf/*; do [ -f "$f" ] && shelf+=("$(basename "$f")=$f"); done
commit_files claude/paper-issues no "${shelf[@]}"
