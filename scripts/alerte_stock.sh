#!/usr/bin/env bash
# Stock de posts bas : une seule issue GitHub ouverte à la fois, fermée quand le stock remonte.
# Ce n'est pas une erreur : l'exécution reste verte.
set -u
title="AutoPost : bientôt plus de nouveaux posts"
num=$(gh issue list --state open --search "\"$title\" in:title" --json number --jq '.[0].number' 2>/dev/null)
if [ "${STOCK_BAS:-false}" = "true" ]; then
  [ -n "${num:-}" ] && { echo "Alerte de stock déjà ouverte (#$num)"; exit 0; }
  gh label create autopost-stock --color FBCA04 --force >/dev/null 2>&1 || true
  gh issue create --title "$title" --label autopost-stock --body "Il reste ${STOCK_POSTS:-?} post(s) validé(s), programmés compris. Sans nouveau ❤️ dans le Studio, les créneaux de posts resteront vides. Les stories continuent normalement." || true
elif [ -n "${num:-}" ]; then
  gh issue close "$num" --comment "Stock reconstitué : ${STOCK_POSTS:-?} posts validés." || true
fi
