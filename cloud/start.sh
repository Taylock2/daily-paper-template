#!/bin/bash
# Start of a cloud run: tools, yesterday's state and the current shelf, then today's front-page data.
cd "$(dirname "$0")/.." || exit 1
# The image's own Pillow is broken, so install a fresh copy over it.
python3 -m pip install -q --ignore-installed pillow recurring-ical-events 2>&1 | grep -v "WARNING: Running pip as" | tail -1
for b in claude/paper-state claude/paper-issues; do git fetch -q origin "$b:refs/remotes/origin/$b" 2>/dev/null; done
if git rev-parse -q --verify origin/claude/paper-state >/dev/null; then
  for f in $(git ls-tree -r --name-only origin/claude/paper-state); do
    mkdir -p "$(dirname "$f")"; git show "origin/claude/paper-state:$f" > "$f"
  done
  echo "state restored"
else
  echo "no saved state yet"
fi
mkdir -p shelf
if git rev-parse -q --verify origin/claude/paper-issues >/dev/null; then
  for f in $(git ls-tree --name-only origin/claude/paper-issues); do git show "origin/claude/paper-issues:$f" > "shelf/$f"; done
  echo "shelf restored: $(ls shelf | wc -l) files"
fi
# Reading stats: the Kindle uploads KOReader's statistics to the separate stats repository (cloned beside
# this one when the routine lists it as a source). Map yesterday's shelf, then read what was read.
STATS=""
for f in ../daily-paper-stats/statistics.sqlite3 /home/user/daily-paper-stats/statistics.sqlite3; do
  [ -f "$f" ] && STATS="$(cd "$(dirname "$f")" && pwd)/statistics.sqlite3" && break
done
if [ -n "$STATS" ]; then
  STATS_FILE="$STATS" cloud/py reading.py 2>&1 | tail -2
else
  echo "no uploaded reading stats found (is daily-paper-stats a source of the routine?)"
  # Still map the shelf's issues, so they count once stats arrive.
  STATS_FILE=/nonexistent cloud/py reading.py >/dev/null 2>&1
fi
TZ="$(sed -n 's/^timezone *= *"\(.*\)".*/\1/p' config.toml | head -1)" python3 cloud/home.py "${1:-am}"
