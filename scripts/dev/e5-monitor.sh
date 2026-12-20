#!/usr/bin/env bash
# e5-monitor.sh — dev tool: continuous E5 (manual guidance) observer.
# Logs every outbox transition and a compact telemetry line to a log
# file (default /tmp/e5-monitor.log), 1 Hz, for ~15 min. The agent
# reads the log to report how the E5 experiment unfolds (command
# latencies, ACK round-trips, steering-mode tracking, anomalies).
#
# Usage: bash scripts/dev/e5-monitor.sh [logfile] [iterations]

LOG="${1:-/tmp/e5-monitor.log}"
ITER="${2:-900}"
cd /d/programmation/projets/PVL/kmc || exit 1

last_cmds=""
echo "$(date -u +%H:%M:%S) E5 monitor started (log: $LOG)" >> "$LOG"
for i in $(seq 1 "$ITER"); do
  cmds=$(curl -s "http://localhost:8080/api/commands?limit=6" | python -c "
import sys,json
rows=json.load(sys.stdin)['commands']
print('|'.join('%s:%s:%s:a%s'%(c['short_id'],c['verb'],c['status'],c['attempts']) for c in rows))
" 2>/dev/null)
  if [ -n "$cmds" ] && [ "$cmds" != "$last_cmds" ]; then
    echo "$(date -u +%H:%M:%S) CMDS $cmds" >> "$LOG"
    last_cmds="$cmds"
  fi
  if [ $((i % 2)) -eq 0 ]; then
    curl -s http://localhost:8080/api/telemetry/latest | python -c "
import sys,json,time
d=json.load(sys.stdin); p=d.get('payload',d)
print('%s TELEM met=%s alt=%s vs=%s vv=%s stage=%s thr=%s thrust=%s steer=%s cmd=%s/%s/%s pitch=%s head=%s roll=%s q=%s g=%s status=%s' % (
 time.strftime('%H:%M:%S', time.gmtime()),
 p.get('met'),p.get('alt_asl'),p.get('vel_surface'),p.get('vel_vert'),
 p.get('stage'),p.get('throttle'),p.get('thrust'),p.get('steering'),
 p.get('cmd_h'),p.get('cmd_p'),p.get('cmd_r'),
 p.get('pitch'),p.get('heading'),p.get('roll'),p.get('q'),p.get('g_force'),p.get('status')))
" >> "$LOG" 2>/dev/null
  fi
  sleep 1
done
echo "$(date -u +%H:%M:%S) E5 monitor finished" >> "$LOG"
