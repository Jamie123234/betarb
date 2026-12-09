#!/bin/sh
# Runs inside the GitHub job: one price check every 10 minutes for about an hour, publishing the
# dashboard (gh-pages branch) and the saved data (data branch) after each one.
set -u
MINUTES=${LOOP_MINUTES:-55}
EVERY=${LOOP_EVERY:-600}
REPO_URL="https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git"
end=$(( $(date +%s) + MINUTES * 60 ))

publish() {  # folder branch message
  ( cd "$1" && rm -rf .git && git init -q -b "$2" && git add -A &&
    git -c user.name="betarb" -c user.email="actions@users.noreply.github.com" commit -qm "$3" &&
    git push -fq "$REPO_URL" "$2" ) || echo "could not publish $2"
}

while :; do
  started=$(date +%s)
  uv run --python 3.12 betarb tick || echo "check failed"
  uv run --python 3.12 betarb prune --days 7 > /dev/null || true
  rm -rf site && uv run --python 3.12 betarb export site && touch site/.nojekyll
  stamp=$(date -u +%Y-%m-%dT%H:%MZ)
  mkdir -p saved && cp data/arb.sqlite data/paper.sqlite saved/ 2>/dev/null
  publish saved data "data $stamp"
  publish site gh-pages "dashboard $stamp"
  now=$(date +%s)
  [ $(( now + EVERY )) -ge "$end" ] && break
  sleep $(( EVERY - (now - started) > 0 ? EVERY - (now - started) : 0 ))
done
