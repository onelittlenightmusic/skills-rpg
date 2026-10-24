#!/bin/sh
# Install the battle world (battle-world.yaml) into mywant as the world
# "battle". It does not open it: opening a world puts away the wants on the
# board (saved as the world being left), so that is left to you —
# open "battle" from the GUI's world list, or pass --open.
#
# 使い方:
#   ./battle-world.sh            # install only
#   ./battle-world.sh --open     # install and open it now
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
WORLDS=${MYWANT_WORLDS:-$HOME/.mywant/worlds}
MYWANT=${MYWANT_URL:-http://localhost:8080}

mkdir -p "$WORLDS"
if [ -e "$WORLDS/battle.yaml" ] && [ "$FORCE" != "1" ]; then
  echo "$WORLDS/battle.yaml already exists — leave it, or run with FORCE=1 to replace it."
else
  cp "$HERE/battle-world.yaml" "$WORLDS/battle.yaml"
  echo "installed: $WORLDS/battle.yaml"
fi

if [ "$1" = "--open" ]; then
  curl -sf -X POST "$MYWANT/api/v1/worlds/battle/open" >/dev/null && echo "opened: battle"
fi
