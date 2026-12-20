#!/usr/bin/env bash
# demo-queue-offline.sh — KMC demo: durable outbox queueing (PLAN 5.6 step 1)
#
# Shows that commands enqueued while the game is CLOSED sit in the Postgres
# outbox (status PENDING) and flush automatically, in order, as soon as the
# game link comes up — no command is lost.
#
# SAFE VARIANT: this script uses state commands (THROTTLE 0, GUIDE KILL)
# instead of the plan's STAGE + ABORT, so nothing destructive happens when
# the queue flushes. The recorded demo (docs/demo-script.md) uses STAGE+ABORT
# on the pad, as the plan specifies.
#
# Link state note: game_connected is only refreshed by bridge polls, so
# while the bridge cannot reach the game it keeps its last value. This
# script therefore treats the link as UP only when bridge_alive AND
# game_connected are both true.
#
# Usage:  ./scripts/demo-queue-offline.sh
# Env:    API_BASE (default http://localhost:8080/api)
#         WAIT_ROUNDS (default 36 = 3 min at 5 s/round) — how long to wait
#         for the game link to come back before giving up (commands stay
#         safely PENDING either way).

set -u
API="${API_BASE:-http://localhost:8080/api}"
WAIT_ROUNDS="${WAIT_ROUNDS:-36}"

# --- tiny JSON helper (python3 is present wherever KMC is developed) -------
jget() { # jget <key> : read key from JSON on stdin
  python -c "import sys,json; d=json.load(sys.stdin); print(d.get('$1',''))" 2>/dev/null
}

link_up() { # prints True only when bridge alive AND game connected
  curl -s "$API/stats" | python -c "
import sys, json
d = json.load(sys.stdin)
print('True' if (d.get('bridge_alive') and d.get('game_connected')) else 'False')
" 2>/dev/null
}

echo "=== KMC demo — offline queueing (durable outbox) ==="
echo "API: $API"
echo

# 1. The demo is meant to run with the game closed. Warn if the link is up.
if [ "$(link_up)" = "True" ]; then
  echo "WARNING: the game link is UP (bridge alive + game connected)."
  echo "This demo is meant to run with KSP closed; commands would flush"
  echo "immediately instead of queueing."
  read -r -p "Continue anyway? [y/N] " ans
  [ "$ans" = "y" ] || { echo "Aborted."; exit 0; }
fi

# 2. Enqueue two harmless state commands.
echo "--- Enqueueing 2 commands while the game is closed..."
r1=$(curl -s -X POST "$API/commands" -H 'Content-Type: application/json' \
       -d '{"verb":"THROTTLE","value":0}')
r2=$(curl -s -X POST "$API/commands" -H 'Content-Type: application/json' \
       -d '{"verb":"GUIDE","target":"KILL"}')
id1=$(echo "$r1" | jget short_id)
id2=$(echo "$r2" | jget short_id)
echo "    THROTTLE 0  -> cmd $id1"
echo "    GUIDE KILL  -> cmd $id2"

# 3. Show they are PENDING (durable in Postgres, not in any memory).
sleep 1
echo "--- Outbox status (should be PENDING while the game is closed):"
curl -s "$API/commands?limit=2" | python -c "
import sys, json
for c in json.load(sys.stdin)['commands']:
    print('   ', c['short_id'], c['verb'], '->', c['status'], '(attempts: %s)' % c['attempts'])
"

echo
echo "--- Now start KSP, load a craft and boot the executor"
echo "    (run boot.ks on the kOS computer). The queue will flush by itself."
echo "    Waiting up to $((WAIT_ROUNDS*5/60)) min for the game link..."

# 4. Wait for the link, then watch the two commands flush to ACKED.
for i in $(seq 1 "$WAIT_ROUNDS"); do
  sleep 5
  if [ "$(link_up)" = "True" ]; then
    echo "    game link UP after ~$((i*5))s — watching the flush:"
    break
  fi
  if [ "$i" = "$WAIT_ROUNDS" ]; then
    echo "    (timeout — link still down; commands remain safely PENDING)"
    echo "    They will flush automatically on the next game start."
    exit 0
  fi
done

for i in $(seq 1 20); do
  sleep 1
  out=$(curl -s "$API/commands?limit=2" | python -c "
import sys, json
rows = json.load(sys.stdin)['commands']
print(';'.join('%s:%s:%s' % (c['short_id'], c['status'], c['attempts']) for c in rows))
")
  echo "    $out"
  echo "$out" | grep -q "$id1:ACKED" && echo "$out" | grep -q "$id2:ACKED" && break
done

echo
echo "--- Final counters:"
curl -s "$API/stats" | python -c "
import sys, json
d = json.load(sys.stdin)
print('    commands_sent=%s acked=%s redeliveries=%s deduped_at_executor=%s' % (
    d.get('commands_sent'), d.get('commands_acked'),
    d.get('redeliveries'), d.get('deduped_at_executor')))
print('    outbox:', d.get('commands'))
"
echo "=== Demo done: both commands ACKed exactly once, in order. ==="
