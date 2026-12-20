#!/usr/bin/env python3
"""telnet_type.py — attach to CPU 1, type ONE line, capture output.

Usage: python telnet_type.py <line> [wait_seconds] [outfile]
Example: python telnet_type.py "GUIDE zz000001 KILL" 3 scripts/type_output.txt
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


line = sys.argv[1]
wait = float(sys.argv[2]) if len(sys.argv) > 2 else 3.0
outfile = sys.argv[3] if len(sys.argv) > 3 else "scripts/type_output.txt"

out = []
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(5)
try:
    s.connect((HOST, PORT))
    time.sleep(1)
    drain(s)  # attach menu
    s.sendall(b"1\r")
    time.sleep(2)
    out.append("=== BUFFER AT ATTACH ===")
    out.append(drain(s, timeout=1.5)[-500:])
    out.append(f"=== TYPE: {line} ===")
    s.sendall(line.encode() + b"\r")
    time.sleep(wait)
    out.append("=== OUTPUT ===")
    out.append(drain(s, timeout=2.0))
except Exception as e:
    out.append(f"\nError: {e}")
finally:
    s.close()

text = "\n".join(out)
with open(outfile, "w", encoding="utf-8") as f:
    f.write(text)
print("written", len(text), "chars to", outfile)
