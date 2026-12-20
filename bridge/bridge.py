"""
KMC bridge service.

Connects to the kOS telnet server, attaches to a vessel's CPU,
and runs the telemetry + command path (PLAN.md milestone 2):

- Telemetry: parses <<< {json} >>> frames from the terminal stream
  and forwards them to core-api.
- Commands: polls core-api for SENT outbox rows, types the order
  lines into the terminal (TERMINAL:INPUT on the executor), and
  reports ACK/NAK back to core-api.

The poll (GET /api/bridge/poll?game_connected=...) doubles as the
bridge heartbeat: core-api uses it to detect bridge loss and to know
whether the game link is up (attached + fresh telemetry).

Env vars:
  KOS_HOST       — kOS telnet host (default: host.docker.internal)
  KOS_PORT       — kOS telnet port (default: 5410)
  CPU_INDEX      — CPU selection number in attach menu (default: 1)
  CORE_API_URL   — core-api base URL (default: http://core-api:8000)
  EXECUTOR_SCRIPT — script name to run (default: executor)
  RECONNECT_MIN  — min reconnect backoff seconds (default: 1)
  RECONNECT_MAX  — max reconnect backoff seconds (default: 30)
  POLL_INTERVAL  — seconds between core-api polls (default: 0.3)
  TYPE_CHAR_DELAY — seconds between typed chars (default: 0.01)
  TELEM_FRESHNESS — telemetry age before executor considered down (default: 5.0)
"""

import json
import logging
import os
import random
import socket
import time
import urllib.request
import urllib.error

from telnet_client import TelnetClient
from parser import LineAssembler, strip_escape_sequences

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("bridge")

# Configuration from environment
KOS_HOST = os.getenv("KOS_HOST", "host.docker.internal")
KOS_PORT = int(os.getenv("KOS_PORT", "5410"))
CPU_INDEX = os.getenv("CPU_INDEX", "1")
CORE_API_URL = os.getenv("CORE_API_URL", "http://core-api:8000")
EXECUTOR_SCRIPT = os.getenv("EXECUTOR_SCRIPT", "executor")
RECONNECT_MIN = float(os.getenv("RECONNECT_MIN", "1"))
RECONNECT_MAX = float(os.getenv("RECONNECT_MAX", "30"))
# Command path (milestone 2)
POLL_INTERVAL = float(os.getenv("POLL_INTERVAL", "0.3"))       # seconds between core-api polls
TYPE_CHAR_DELAY = float(os.getenv("TYPE_CHAR_DELAY", "0.01"))   # seconds between typed chars
TELEM_FRESHNESS = float(os.getenv("TELEM_FRESHNESS", "5.0"))    # telemetry older than this = executor not running


class Bridge:
    def __init__(self):
        self.client: TelnetClient | None = None
        self.assembler = LineAssembler()
        self.connected = False
        self.attached = False
        self._reconnect_delay = RECONNECT_MIN
        # Command path state
        self.last_telemetry_time = 0.0
        self.last_poll_time = 0.0
        # (short_id, attempts) pairs already typed — the executor dedups
        # event verbs, so re-typing is safe; the cache just avoids
        # duplicate typing within one delivery incarnation.
        self.typed_cache: set[tuple[str, int]] = set()
        # Chaos mode (PLAN 5.5) — local latch state, updated from the
        # chaos flags in poll responses.
        self.chaos_drop_next_ack = False
        self.chaos_drop_next_command = False
        self.chaos_drop_ack_prob = 0.0
        # One-shot flags consumed locally but not yet cleared server-side.
        self.chaos_pending_clear: set[str] = set()

    def run(self) -> None:
        """Main loop: connect, read, forward. Reconnect on failure."""
        while True:
            try:
                self._connect_and_run()
            except (ConnectionError, OSError) as e:
                log.warning("Connection lost: %s", e)
            except Exception as e:
                log.error("Unexpected error: %s", e, exc_info=True)
            finally:
                self._cleanup()

            log.info("Reconnecting in %.0fs...", self._reconnect_delay)
            time.sleep(self._reconnect_delay)
            self._reconnect_delay = min(
                self._reconnect_delay * 2, RECONNECT_MAX
            )

    def _connect_and_run(self) -> None:
        """Connect, attach, start executor, read stream."""
        log.info("Connecting to %s:%d...", KOS_HOST, KOS_PORT)
        self.client = TelnetClient(KOS_HOST, KOS_PORT, timeout=0.25)
        self.client.connect()
        self.connected = True
        self._reconnect_delay = RECONNECT_MIN
        log.info("Connected. Reading attach menu...")

        # Read the welcome menu (wait for the ">" prompt)
        self._read_until(">", timeout=10)
        # Give negotiation time to fully settle — kOS keeps negotiating
        # for several seconds after the menu appears
        time.sleep(3.0)
        self._read_available()

        # Select CPU by typing its number + Enter, mimicking human typing.
        # kOS docs say the Return key is 0x0D (CR) for input.
        # Send characters slowly — the menu input parser is fragile.
        log.info("Attaching to CPU #%s...", CPU_INDEX)
        for ch in CPU_INDEX:
            self.client.send(ch)
            time.sleep(0.3)
        self.client.send("\r")  # Return key = CR only, per kOS docs

        # Wait for the server's response — it can take several seconds
        log.info("Waiting for attach response...")
        time.sleep(5.0)
        response = self._read_available()
        response_clean = strip_escape_sequences(response)
        if "Garbled" in response_clean or "Try again" in response_clean:
            log.error("ATTACH FAILED: server rejected selection. Response: %r", response_clean[:300])
            raise ConnectionError("CPU attach rejected by server")
        if "Choose a CPU" in response_clean:
            log.error("ATTACH FAILED: menu re-displayed (selection not accepted). Response: %r", response_clean[:300])
            raise ConnectionError("CPU attach rejected by server")
        if "No such number" in response_clean or "<NONE>" in response_clean:
            log.error("ATTACH FAILED: no CPU #%s on the menu (no vessel with a powered kOS CPU loaded?). Response: %r",
                      CPU_INDEX, response_clean[:300])
            raise ConnectionError("CPU attach rejected by server")
        self.attached = True
        log.info("Attached. Watching telemetry stream (executor must be running).")

        # Main read loop — forward everything to the parser.
        # Detect kOS-initiated detaches and re-attach automatically.
        # Send IAC NOP keepalive every 5s — kOS detaches idle clients after ~12s.
        # Poll core-api for outgoing commands every POLL_INTERVAL.
        log.info("Read loop active. Forwarding telemetry to %s", CORE_API_URL)
        IAC_NOP = b'\xff\xf1'
        last_keepalive = time.monotonic()
        while True:
            now = time.monotonic()
            # Send keepalive every 5 seconds to prevent kOS inactivity timeout
            if now - last_keepalive >= 5.0:
                self.client._send_bytes(IAC_NOP)
                last_keepalive = now

            # Poll core-api for outgoing commands (also the heartbeat)
            if now - self.last_poll_time >= POLL_INTERVAL:
                self.last_poll_time = now
                self._poll_commands()

            try:
                data = self.client.recv()
            except (socket.timeout, TimeoutError):
                continue  # No data — loop around for keepalive/poll checks
            if not data:
                continue
            text = data.decode("utf-8", errors="replace")

            # Detect kOS detach: session returned to attach menu
            if "Detaching from" in text or "Choose a CPU to attach" in text:
                log.warning("kOS detached us. Re-attaching...")
                self.attached = False
                self._reattach()
                last_keepalive = time.monotonic()
                continue

            lines = self.assembler.feed(data)
            for line in lines:
                self._handle_line(line)

    def _reattach(self) -> None:
        """Re-attach to the CPU after a kOS-initiated detach.

        The executor keeps running on the CPU during detach. After
        re-attaching, we see the same terminal output (clone mode).
        We do NOT re-send 'run executor.' — it's already running.
        """
        # Wait for the attach menu to fully render
        time.sleep(2.0)
        self._read_available()

        log.info("Re-attaching to CPU #%s...", CPU_INDEX)
        for ch in CPU_INDEX:
            self.client.send(ch)
            time.sleep(0.3)
        self.client.send("\r")
        time.sleep(5.0)
        response = self._read_available()
        response_clean = strip_escape_sequences(response)
        if "Garbled" in response_clean or "Choose a CPU" in response_clean:
            log.error("Re-attach failed: %r", response_clean[:200])
            raise ConnectionError("Re-attach rejected")
        if "No such number" in response_clean or "<NONE>" in response_clean:
            log.error("Re-attach failed: CPU #%s gone from menu: %r", CPU_INDEX, response_clean[:200])
            raise ConnectionError("Re-attach rejected")
        self.attached = True
        log.info("Re-attached successfully.")

    # ---- chaos mode (PLAN 5.5) ----

    def _chaos_update_from_poll(self, c: dict) -> None:
        """Update local chaos state from a poll response.

        One-shot flags LATCH: a false in a later poll must not clear a
        flag the server already passed but we haven't consumed yet.
        The probability flag is persistent and authoritative.
        """
        if c.get("drop_next_ack"):
            self.chaos_drop_next_ack = True
        if c.get("drop_next_command"):
            self.chaos_drop_next_command = True
        self.chaos_drop_ack_prob = float(c.get("drop_ack_prob") or 0.0)

    def _chaos_should_drop_ack(self) -> bool:
        """Consume ACK-drop flags; True means swallow this ACK (do not
        report it to core-api — the row stays SENT for redelivery)."""
        if self.chaos_drop_next_ack:
            self.chaos_drop_next_ack = False
            self.chaos_pending_clear.add("drop_next_ack")
            return True
        if self.chaos_drop_ack_prob > 0 and random.random() < self.chaos_drop_ack_prob:
            return True
        return False

    def _chaos_should_drop_command(self) -> bool:
        """Consume the one-shot command-drop flag."""
        if self.chaos_drop_next_command:
            self.chaos_drop_next_command = False
            self.chaos_pending_clear.add("drop_next_command")
            return True
        return False

    def _chaos_flush_clears(self) -> None:
        """POST consumed one-shot clears back to core-api so the server
        and UI state stay accurate. Called at the start of each poll,
        before the GET — single-threaded loop, so no stale re-latch."""
        for flag in sorted(self.chaos_pending_clear):
            try:
                req = urllib.request.Request(
                    f"{CORE_API_URL}/api/chaos",
                    data=json.dumps({flag: False}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=3) as resp:
                    resp.read()
                log.info("CHAOS: cleared %s server-side (consumed)", flag)
            except Exception as e:
                log.warning("CHAOS: failed to clear %s: %s", flag, e)
                continue  # keep pending — retried on the next poll
            self.chaos_pending_clear.discard(flag)

    def _handle_line(self, line) -> None:
        """Handle a parsed line from the terminal stream."""
        if line.is_telemetry and line.telemetry:
            self.last_telemetry_time = time.monotonic()
            self._forward_telemetry(line.telemetry)
        elif line.is_ack:
            if self._chaos_should_drop_ack():
                log.warning("CHAOS: swallowed ACK %s%s — row stays SENT for redelivery/dedup",
                            line.ack_id, " DUP" if line.ack_dup else "")
                return
            log.info("ACK: %s%s", line.ack_id, " DUP" if line.ack_dup else "")
            self._post_ack(line.ack_id, dup=line.ack_dup)
        elif line.is_nak:
            log.warning("NAK: %s (%s)", line.nak_id, line.nak_reason)
            if line.nak_id and line.nak_id != "?":
                self._post_ack(line.nak_id, nak=line.nak_reason or "unknown")
        elif line.clean:
            log.info("noise: %r", line.clean[:200])

    # ---- command path (milestone 2) ----

    def _game_connected(self) -> bool:
        """True when attached AND telemetry is fresh (executor running)."""
        return (self.attached
                and self.last_telemetry_time > 0
                and (time.monotonic() - self.last_telemetry_time) < TELEM_FRESHNESS)

    def _poll_commands(self) -> None:
        """Poll core-api for SENT commands; type the ones not yet typed.

        The poll doubles as the bridge heartbeat: core-api uses it to
        detect bridge loss and to know whether the game link is up.
        """
        if not self.client:
            return
        self._chaos_flush_clears()
        gc = self._game_connected()
        url = (f"{CORE_API_URL}/api/bridge/poll"
               f"?game_connected={'true' if gc else 'false'}")
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            log.warning("Poll failed: %s", e)
            return

        self._chaos_update_from_poll(data.get("chaos") or {})

        if not gc:
            # Executor not confirmed running — don't type into the void.
            return

        for cmd in data.get("commands", []):
            key = (cmd["short_id"], cmd["attempts"])
            if key in self.typed_cache:
                continue
            line = cmd.get("line", "")
            if not line:
                continue
            if self._chaos_should_drop_command():
                # Skip this delivery attempt entirely: cache the key so
                # the row is not typed on the next poll either — it stays
                # SENT until the dispatcher's ACK timeout redelivers it
                # (new attempts number = new key), demonstrating
                # retry/backoff.
                self.typed_cache.add(key)
                log.warning("CHAOS: dropped command %s (attempt %d) before delivery — stays SENT for retry/backoff",
                            cmd["short_id"], cmd["attempts"])
                continue
            log.info("Typing order: %r (attempt %d)", line, cmd["attempts"])
            try:
                self._type_line(line)
                self.typed_cache.add(key)
            except Exception as e:
                log.warning("Failed to type order %r: %s", line, e)
                raise  # connection problem — let the reconnect logic handle it

        # Bound the cache; keys include attempts so old entries never match.
        if len(self.typed_cache) > 256:
            self.typed_cache.clear()

    def _type_line(self, line: str) -> None:
        """Type an order line into the kOS terminal, CR-terminated.

        kOS Return key is CR only (0x0D). Characters are typed with a
        small delay — the executor reads ~1 char/frame and kOS buffers
        the input, but pacing avoids overflowing the terminal.
        """
        for ch in line:
            self.client.send(ch)
            time.sleep(TYPE_CHAR_DELAY)
        self.client.send("\r")

    def _post_ack(self, short_id: str, dup: bool = False,
                  nak: str | None = None) -> None:
        """Report an ACK/NAK from the executor to core-api."""
        payload = {"short_id": short_id, "dup": dup}
        if nak:
            payload["nak"] = nak
        try:
            req = urllib.request.Request(
                f"{CORE_API_URL}/api/bridge/ack",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                resp.read()
        except Exception as e:
            log.warning("Failed to post ACK/NAK for %s: %s", short_id, e)

    def _forward_telemetry(self, telemetry: dict) -> None:
        """POST a telemetry sample to core-api."""
        url = f"{CORE_API_URL}/api/telemetry"
        data = json.dumps(telemetry).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                if resp.status not in (200, 201):
                    log.warning("Telemetry POST returned %d", resp.status)
        except urllib.error.URLError as e:
            log.warning("Failed to forward telemetry: %s", e)
        except Exception as e:
            log.warning("Telemetry forward error: %s", e)

    def _read_until(self, marker: str, timeout: float = 10) -> str:
        """Read from the socket until marker appears or timeout."""
        buf = ""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                data = self.client.recv()
                text = data.decode("utf-8", errors="replace")
                buf += text
                if marker in buf:
                    break
            except (socket.timeout, TimeoutError):
                break
        return buf

    def _read_available(self) -> str:
        """Read whatever is available without blocking."""
        try:
            data = self.client.recv_available()
            return data.decode("utf-8", errors="replace")
        except Exception:
            return ""

    def _cleanup(self) -> None:
        self.connected = False
        self.attached = False
        self.last_telemetry_time = 0.0  # game link considered down
        if self.client:
            self.client.close()
            self.client = None


if __name__ == "__main__":
    log.info("KMC bridge starting (telemetry + command path)")
    log.info("  KOS_HOST=%s KOS_PORT=%d CPU_INDEX=%s", KOS_HOST, KOS_PORT, CPU_INDEX)
    log.info("  CORE_API_URL=%s", CORE_API_URL)
    log.info("  POLL_INTERVAL=%.2fs TYPE_CHAR_DELAY=%.3fs", POLL_INTERVAL, TYPE_CHAR_DELAY)
    bridge = Bridge()
    bridge.run()
