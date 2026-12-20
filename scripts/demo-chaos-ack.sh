#!/usr/bin/env bash
# demo-chaos-ack.sh — KMC demo: lost ACK -> redelivery (PLAN 5.6 step 3)
#
# Arms the chaos flag drop_next_ack, sends ONE command, and shows the
# at-least-once delivery cycle live:
#   SENT -> (ACK swallowed by the bridge — chaos flags ride in the poll
#   responses) -> ACK-timeout retry -> ACKed.
#
# Verb class matters (executor.ks):
#   - EVENT verbs (STAGE, ABORT): the executor dedups by cmdId, so the
#     redelivery gets "ACK <id> DUP" and is NOT re-executed -> exactly
#     one effect via dedup. Counters: redeliveries +1, deduped +1.
#     >>> Use only on the pad (STAGE fires a stage, ABORT panics).
#   - STATE verbs (GUIDE, THROTTLE): naturally idempotent, NO dedup —
#     the redelivery re-applies the same lock and gets a plain ACK ->
#     exactly one effect via idempotence. Counters: redeliveries +1,
#     deduped unchanged. Safe default below: THROTTLE 0.
#
# Usage:  ./scripts/demo-chaos-ack.sh              # safe: THROTTLE 0
#         VERB=STAGE ./scripts/demo-chaos-ack.sh   # pad only!
# Env:    API_BASE (default http://localhost:8080/api)
#         VERB (default THROTTLE), VALUE (default 0)

set -u
API="${API_BASE:-http://localhost:8080/api}"
VERB="${VERB:-THROTTLE}"
VALUE="${VALUE:-0}"

jget() { python -c "import sys,json; d=json.load(sys.stdin); print(d.get('$1',''))" 2>/dev/null; }

case "$VERB" in
  STAGE|ABORT) CLASS="event"; BODY="{\"verb\":\"$VERB\"}" ;;
  THROTTLE)    CLASS="state"; BODY="{\"verb\":\"THROTTLE\",\"value\":$VALUE}" ;;
  GUIDE)       CLASS="state"; BODY="{\"verb\":\"GUIDE\",\"target\":\"${TARGET:-KILL}\"}" ;;
  *) echo "Unknown VERB '$VERB' (STAGE|ABORT|THROTTLE|GUIDE)"; exit 1 ;;
esac

echo "=== KMC demo — lost ACK, redelivery ($VERB, $CLASS class) ==="
echo "API: $API"
echo

# 1. This demo needs the game link UP (the executor must answer ACKs).
game=$(curl -s "$API/stats" | jget game_connected)
if [ "$game" != "True" ]; then
  echo "ERROR: game_connected is not true. Start KSP and boot the executor first."
  exit 1
fi

if [ "$CLASS" = "event" ]; then
  echo "WARNING: $VERB is an EVENT command — it has a real effect in game."
  echo "Run this ON THE PAD ONLY (abort actions configured for ABORT)."
else
  echo "This sends $VERB $VALUE — a state command, idempotent by nature."
  echo "THROTTLE 0 sets the throttle to 0: do NOT run mid-burn."
fi
echo "Press Enter to continue, Ctrl+C to abort."
read -r

# 2. Counters before.
echo "--- Counters before:"
curl -s "$API/stats" | python -c "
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
  -d "$BODY")
cid=$(echo "$resp" | jget short_id)
echo "--- Sent $VERB as cmd $cid — watching status (1 sample/s):"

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
if [ "$CLASS" = "event" ]; then
  echo "Expected: redeliveries +1, deduped_at_executor +1, row ACKED,"
  echo "and the effect happened exactly ONCE in game (executor dedup)."
else
  echo "Expected: redeliveries +1, row ACKED, plain ACK (state verbs are"
  echo "not deduped — the redelivery re-applied the same lock harmlessly)."
  echo "For the DUP centerpiece, use an event verb on the pad:"
  echo "  VERB=STAGE ./scripts/demo-chaos-ack.sh"
fi
echo "=== Demo done. ==="
