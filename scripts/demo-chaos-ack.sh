#!/usr/bin/env bash
# demo-chaos-ack.sh — KMC demo: lost ACK -> redelivery -> dedup (PLAN 5.6 step 3)
#
# Arms the chaos flag drop_next_ack, sends ONE harmless state command, and
# shows the full at-least-once + idempotent-consumer cycle live:
#   SENT -> (ACK dropped by core-api) -> retry -> executor answers
#   "ACK <id> DUP" -> row ACKED, deduped_at_executor +1.
# The command's EFFECT happens exactly once despite two deliveries.
#
# SAFE VARIANT: uses THROTTLE 0 (sets throttle to 0 once). Do NOT run this
# mid-burn. The plan's recorded demo uses ABORT on the pad instead.
#
# Usage:  ./scripts/demo-chaos-ack.sh
# Env:    API_BASE (default http://localhost:8080/api)

set -u
API="${API_BASE:-http://localhost:8080/api}"

jget() { python -c "import sys,json; d=json.load(sys.stdin); print(d.get('$1',''))" 2>/dev/null; }

echo "=== KMC demo — lost ACK, redelivery, executor dedup ==="
echo "API: $API"
echo

# 1. This demo needs the game link UP (the executor must answer ACKs).
game=$(curl -s "$API/stats" | jget game_connected)
if [ "$game" != "True" ]; then
  echo "ERROR: game_connected is not true. Start KSP and boot the executor first."
  exit 1
fi

echo "This will send THROTTLE 0 exactly once (throttle goes to 0)."
echo "Do NOT run mid-burn. Press Enter to continue, Ctrl+C to abort."
read -r

# 2. Counters before.
before=$(curl -s "$API/stats")
echo "--- Counters before:"
echo "$before" | python -c "
import sys, json
d = json.load(sys.stdin)
print('    sent=%s acked=%s redeliveries=%s deduped=%s' % (
    d.get('commands_sent'), d.get('commands_acked'),
    d.get('redeliveries'), d.get('deduped_at_executor')))
"

# 3. Arm drop_next_ack (self-disarms when consumed).
curl -s -X POST "$API/chaos" -H 'Content-Type: application/json' \
  -d '{"drop_next_ack":true}' > /dev/null
echo "--- Chaos armed: drop_next_ack=true"

# 4. Send the command.
resp=$(curl -s -X POST "$API/commands" -H 'Content-Type: application/json' \
  -d '{"verb":"THROTTLE","value":0}')
cid=$(echo "$resp" | jget short_id)
echo "--- Sent THROTTLE 0 as cmd $cid — watching status (1 sample/s):"

# 5. Poll the outbox row until ACKED (ACK timeout 5 s + backoff => ~6-7 s cycle).
last=""
for i in $(seq 1 25); do
  sleep 1
  line=$(curl -s "$API/commands?limit=10" | python -c "
import sys, json
for c in json.load(sys.stdin)['commands']:
    if c['short_id'] == '$cid':
        print('%s attempts=%s' % (c['status'], c['attempts']))
        break
")
  if [ -n "$line" ] && [ "$line" != "$last" ]; then
    echo "    t+${i}s  $line"
    last="$line"
  fi
  echo "$line" | grep -q "ACKED" && break
done

# 6. Make sure the chaos flag is off (it self-clears when consumed).
curl -s -X POST "$API/chaos" -H 'Content-Type: application/json' \
  -d '{"drop_next_ack":false}' > /dev/null

# 7. Counters after — the proof.
echo "--- Counters after:"
curl -s "$API/stats" | python -c "
import sys, json
d = json.load(sys.stdin)
print('    sent=%s acked=%s redeliveries=%s deduped=%s' % (
    d.get('commands_sent'), d.get('commands_acked'),
    d.get('redeliveries'), d.get('deduped_at_executor')))
"
echo
echo "Expected: redeliveries +1, deduped_at_executor +1, row ACKED,"
echo "and the throttle moved to 0 exactly ONCE in game."
echo "=== Demo done. ==="
