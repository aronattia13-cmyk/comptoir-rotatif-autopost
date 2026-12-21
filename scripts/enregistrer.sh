#!/usr/bin/env bash
# Enregistre data/ sur main tout de suite (réservation avant envoi). Code 0 = enregistré chez GitHub.
set -u
git config user.name "comptoir-bot"
git config user.email "comptoir-bot@users.noreply.github.com"
git add data
git diff --cached --quiet || git commit -q -m "$1" || exit 1
for essai in 1 2 3; do
  if git pull --rebase -q origin main; then
    git push -q origin HEAD:main && exit 0
  else
    git rebase --abort 2>/dev/null
  fi
  sleep $((essai * 3))
done
exit 1
