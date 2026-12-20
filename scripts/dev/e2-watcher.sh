#!/usr/bin/env bash
# e2-watcher.sh — dev tool: run the E2 offline-queue demo automatically
# when the game link goes down (user choice 2026-12-20).
#
# Watches /api/stats; when the link is confirmed down (bridge_alive AND
# game_connected both required for "up" — game_connected alone goes stale
# when the bridge cannot poll), runs scripts/demo-queue-offline.sh once
# with a 30-minute wait for the game to come back, then exits.
# Output goes to the background process log; the agent is woken on exit.

cd /d/programmation/projets/PVL/kmc || exit 1

link_up() {
  curl -s http://localhost:8080/api/stats | python -c "
import sys, json
d = json.load(sys.stdin)
print('True' if (d.get('bridge_alive') and d.get('game_connected')) else 'False')
" 2>/dev/null
}

echo "$(date -u +%H:%M:%S) E2 watcher armed — waiting for the game link to go down..."
while true; do
  if [ "$(link_up)" != "True" ]; then
    sleep 4 # confirm it is really down, not a scene-change blip
    if [ "$(link_up)" != "True" ]; then
      echo "$(date -u +%H:%M:%S) link DOWN confirmed — launching E2 demo (waits up to 30 min for relaunch)"
      WAIT_ROUNDS=360 bash scripts/demo-queue-offline.sh < /dev/null 2>&1
      echo "$(date -u +%H:%M:%S) E2 watcher finished"
      break
    fi
  fi
  sleep 5
done
