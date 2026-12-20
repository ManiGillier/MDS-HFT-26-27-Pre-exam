#!/usr/bin/env python3
"""telnet_peek.py — attach to CPU 1 and capture the terminal buffer.

Stage 2 of the v0.8.2 activation: after REBOOT, boot.ks auto-runs the
executor; this captures the banner + telemetry to confirm the version.
Usage: python telnet_peek.py [seconds] [outfile]
"""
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
    except OSError:
        pass
    return filter_iac(b"".join(chunks)).decode("utf-8", errors="replace")


seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 6.0
outfile = sys.argv[2] if len(sys.argv) > 2 else "scripts/peek_output.txt"

out = []
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(5)
try:
    s.connect((HOST, PORT))
    time.sleep(1)
    drain(s)  # attach menu
    s.sendall(b"1\r")
    time.sleep(2)
    out.append(drain(s, timeout=seconds))
except Exception as e:
    out.append(f"\nError: {e}")
finally:
    s.close()

text = "\n".join(out)
with open(outfile, "w", encoding="utf-8") as f:
    f.write(text)
with open(outfile + ".len", "w") as f:
    f.write(str(len(text)))
print("written", len(text), "chars to", outfile)
