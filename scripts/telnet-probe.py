#!/usr/bin/env python3
"""
telnet-probe.py — standalone kOS telnet validation tool.

Runs on your PC (not in Docker). Connects to the kOS telnet server,
navigates the CPU attach menu, starts the executor, and dumps the
raw + parsed terminal stream to stdout.

Use this during in-game validation (PLAN.md section 7.3) to verify:
- Telnet connection works
- CPU attach menu navigation works
- Executor starts and prints telemetry
- Telemetry lines arrive clean (sentinel framing intact)
- XTERM escape sequences are present (and get stripped by the parser)

Usage:
    python telnet-probe.py [--host 127.0.0.1] [--port 5410] [--cpu 1]
                           [--script executor] [--raw]

Options:
    --host      kOS telnet host (default: 127.0.0.1)
    --port      kOS telnet port (default: 5410)
    --cpu       CPU selection number (default: 1)
    --script    script name to run (default: executor)
    --raw       show raw bytes including escape sequences
    --no-run    don't send "run" command, just watch
"""

import argparse
import sys
import time
import os

# Add bridge directory to path so we can reuse the telnet client and parser
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bridge"))

from telnet_client import TelnetClient
from parser import LineAssembler, strip_escape_sequences


def main():
    parser = argparse.ArgumentParser(description="kOS telnet validation probe")
    parser.add_argument("--host", default="127.0.0.1", help="kOS telnet host")
    parser.add_argument("--port", type=int, default=5410, help="kOS telnet port")
    parser.add_argument("--cpu", default="1", help="CPU selection number")
    parser.add_argument("--script", default="executor", help="script to run")
    parser.add_argument("--raw", action="store_true", help="show raw bytes")
    parser.add_argument("--no-run", action="store_true", help="don't send run command")
    args = parser.parse_args()

    print(f"Connecting to {args.host}:{args.port}...")
    client = TelnetClient(args.host, args.port, width=200, height=55)

    try:
        client.connect()
        print("Connected. Reading attach menu...")
    except Exception as e:
        print(f"FAILED to connect: {e}")
        print()
        print("Troubleshooting:")
        print("  1. Is KSP running with a vessel loaded?")
        print("  2. Is the kOS telnet server enabled? (app launcher -> Telnet)")
        print("  3. Is 'Simulate in Background' ON in KSP settings?")
        print("  4. Is the port correct? (default 5410)")
        sys.exit(1)

    assembler = LineAssembler()

    # Read the welcome menu
    print("\n--- Attach menu ---")
    buf = b""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            data = client.recv()
            buf += data
            text = data.decode("utf-8", errors="replace")
            if args.raw:
                print(repr(data))
            else:
                clean = strip_escape_sequences(text)
                if clean.strip():
                    print(clean, end="")
            if b">" in buf:
                break
        except Exception:
            break

    # Select CPU
    print(f"\n--- Attaching to CPU #{args.cpu} ---")
    client.send_line(args.cpu)
    time.sleep(1.0)

    # Drain any response
    try:
        while True:
            data = client.recv_available()
            if not data:
                break
            if args.raw:
                print(repr(data))
    except Exception:
        pass

    if not args.no_run:
        print(f"--- Starting script '{args.script}' ---")
        client.send_line(f"run {args.script}.")
        time.sleep(0.5)

    print("\n--- Live stream (Ctrl-C to quit) ---")
    print("Telemetry frames are highlighted. Noise is dimmed.")
    print()

    telemetry_count = 0
    noise_count = 0
    garbled_count = 0

    try:
        while True:
            data = client.recv()
            if not data:
                continue

            if args.raw:
                print(repr(data))

            lines = assembler.feed(data)
            for line in lines:
                if line.is_telemetry and line.telemetry:
                    telemetry_count += 1
                    # Pretty-print key fields
                    t = line.telemetry
                    parts = []
                    if "met" in t:
                        parts.append(f"T+{t['met']:.0f}s")
                    if "alt_asl" in t:
                        parts.append(f"alt={t['alt_asl']:.0f}m")
                    if "vel_orbit" in t:
                        parts.append(f"vel={t['vel_orbit']:.0f}m/s")
                    if "apo" in t and t["apo"] is not None and t["apo"] >= 0:
                        parts.append(f"apo={t['apo']:.0f}m")
                    if "peri" in t and t["peri"] is not None and t["peri"] >= 0:
                        parts.append(f"peri={t['peri']:.0f}m")
                    if "dv_total" in t:
                        parts.append(f"dV={t['dv_total']:.0f}m/s")
                    if "stage" in t:
                        parts.append(f"stage={t['stage']}")
                    if "status" in t:
                        parts.append(f"status={t['status']}")
                    print(f"  [TELEM #{telemetry_count}] {' | '.join(parts)}")
                elif line.is_ack:
                    print(f"  [ACK] {line.ack_id}")
                elif line.is_nak:
                    print(f"  [NAK] {line.nak_id}: {line.nak_reason}")
                elif line.clean:
                    noise_count += 1
                    if "<<<" in line.clean or ">>>" in line.clean:
                        garbled_count += 1
                        print(f"  [GARBLED] {line.clean[:100]}")
                    elif noise_count <= 20 or noise_count % 50 == 0:
                        print(f"  [noise] {line.clean[:100]}")

    except KeyboardInterrupt:
        print("\n\n--- Session summary ---")
        print(f"  Telemetry frames: {telemetry_count}")
        print(f"  Noise lines:      {noise_count}")
        print(f"  Garbled frames:   {garbled_count}")
        print(f"  Parser stats:     {assembler.stats}")
    except ConnectionError as e:
        print(f"\nConnection lost: {e}")
    finally:
        client.close()

    # Validation verdict
    print()
    if telemetry_count > 0 and garbled_count == 0:
        print("RESULT: PASS — clean telemetry received")
        sys.exit(0)
    elif telemetry_count > 0 and garbled_count > 0:
        print(f"RESULT: PARTIAL — {telemetry_count} clean, {garbled_count} garbled")
        sys.exit(1)
    else:
        print("RESULT: FAIL — no telemetry received")
        print()
        print("Check:")
        print("  - Did the executor script start? (look for 'KMC executor' in output)")
        print("  - Are there script errors? (look for error messages)")
        print("  - Is the script on the vessel's volume?")
        sys.exit(1)


if __name__ == "__main__":
    main()
