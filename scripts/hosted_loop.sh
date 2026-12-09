#!/bin/sh
# Runs inside the GitHub job: one price check every 2 minutes for about an hour. The saved data
# (data branch) is pushed after every check; the dashboard (gh-pages branch) every 10 minutes,
# because GitHub Pages limits how often a site rebuilds.
set -u
MINUTES=${LOOP_MINUTES:-55}
EVERY=${LOOP_EVERY:-120}
PAGE_EVERY=${PAGE_EVERY:-600}
last_page=0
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
  uv run --python 3.12 betarb prune --days 7 --quiet-hours 2 > /dev/null || true
  rm -rf site && uv run --python 3.12 betarb export site && touch site/.nojekyll
  stamp=$(date -u +%Y-%m-%dT%H:%MZ)
  mkdir -p saved && cp data/arb.sqlite data/paper.sqlite data/paper-wider.sqlite saved/ 2>/dev/null
  publish saved data "data $stamp"
  now=$(date +%s)
  last_round=$([ $(( now + EVERY )) -ge "$end" ] && echo 1 || echo 0)
  if [ $(( now - last_page )) -ge "$PAGE_EVERY" ] || [ "$last_round" = 1 ]; then
    publish site gh-pages "dashboard $stamp"
    last_page=$now
  fi
  [ "$last_round" = 1 ] && break
  sleep $(( EVERY - (now - started) > 0 ? EVERY - (now - started) : 0 ))
done
