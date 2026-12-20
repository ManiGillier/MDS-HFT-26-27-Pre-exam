#!/usr/bin/env python3
"""telnet_run.py — deploy + run a kOS script and capture terminal output.

Usage:
    python telnet_run.py <script> [--file <local path>] [--wait <seconds>]
                         [--cmds <cmd1>;<cmd2>;...] [--cmd-delay <seconds>]

Examples:
    python telnet_run.py t_parse --file scripts/t_parse.ks --wait 4
    python telnet_run.py executor --file executor.ks --wait 3 \
        --cmds "GUIDE te000001 UP;THROTTLE te000002 0.5" --cmd-delay 2

The script is copied from the KSP Ships/Script archive (0:/) to the
vessel volume (1:/) before running. Commands are typed one line at a
time (each followed by CR), the way the bridge will type them.
"""

import argparse
import socket
import sys
import time

HOST = "127.0.0.1"
PORT = 5410


def filter_iac(data: bytes) -> bytes:
    filtered = bytearray()
    i = 0
    while i < len(data):
        if data[i] == 0xFF:
            i += 2
            if i < len(data) and data[i - 1] in (0xFB, 0xFC, 0xFD, 0xFE):
                i += 1
        else:
            filtered.append(data[i])
            i += 1
    return bytes(filtered)


def drain(s: socket.socket, timeout: float = 1.0) -> str:
    chunks = []
    s.settimeout(timeout)
    try:
        while True:
            d = s.recv(8192)
            if not d:
                break
            chunks.append(d)
    except socket.timeout:
        pass
    return filter_iac(b"".join(chunks)).decode("utf-8", errors="replace")


def send(s: socket.socket, cmd: str, wait: float = 2.0) -> str:
    s.sendall(cmd.encode() + b"\r")
    time.sleep(wait)
    return drain(s, timeout=1.0)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("script", help="script name on the volume (no extension)")
    ap.add_argument("--file", help="local file to copy to Ships/Script first")
    ap.add_argument("--wait", type=float, default=4.0, help="capture seconds after run")
    ap.add_argument("--cmds", default="", help="semicolon-separated command lines to type after run")
    ap.add_argument("--cmd-delay", type=float, default=2.0, help="seconds between typed commands")
    ap.add_argument("--out", default="telnet_run_output.txt", help="output file")
    args = ap.parse_args()

    if args.file:
        import shutil
        import os
        dest = "C:/SteamLibrary/steamapps/common/Kerbal Space Program/Ships/Script"
        shutil.copy(args.file, os.path.join(dest, args.script + ".ks"))
        print(f"copied {args.file} -> {dest}/{args.script}.ks")

    out = []
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(5)
    try:
        s.connect((HOST, PORT))
        time.sleep(1)
        drain(s)  # attach menu

        out.append("=== ATTACH ===")
        out.append(send(s, "1", wait=3.0)[:400])

        # Break any running script (telnet Interrupt Process = ctrl-C).
        # Also flushes pending typed-ahead input per kOS telnet docs.
        out.append("=== IAC IP (break running script) ===")
        s.sendall(b"\xff\xf4")
        time.sleep(2.0)
        out.append(drain(s, timeout=1.5)[:400])

        out.append("=== COPYPATH ===")
        out.append(send(s, f'copypath("0:/{args.script}.ks", "1:/{args.script}.ks").', wait=2.0)[:300])

        out.append(f"=== RUN {args.script} ===")
        out.append(send(s, f"run {args.script}.", wait=args.wait)[:4000])

        if args.cmds:
            for i, cmd in enumerate(args.cmds.split(";")):
                cmd = cmd.strip()
                if not cmd:
                    continue
                out.append(f"=== TYPE: {cmd} ===")
                out.append(send(s, cmd, wait=args.cmd_delay)[:1500])

        # Final capture window
        out.append("=== FINAL CAPTURE ===")
        time.sleep(2)
        out.append(drain(s, timeout=3.0)[:4000])
    except Exception as e:
        out.append(f"\nError: {e}")
    finally:
        s.close()

    text = "\n".join(out)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"output written to {args.out} ({len(text)} chars)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
