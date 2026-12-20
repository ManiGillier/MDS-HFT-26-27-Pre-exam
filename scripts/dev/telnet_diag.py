#!/usr/bin/env python3
"""telnet_diag.py — full diagnostic: capture menu, attach, type one line,
capture generously. Usage: python telnet_diag.py <line> [outfile]"""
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


line = sys.argv[1] if len(sys.argv) > 1 else "GUIDE zz000002 KILL"
outfile = sys.argv[2] if len(sys.argv) > 2 else "scripts/diag_output.txt"

out = []
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(5)
try:
    s.connect((HOST, PORT))
    time.sleep(2)
    out.append("=== MENU AT CONNECT ===")
    out.append(drain(s, timeout=2.0))
    out.append("=== SEND 1 CR ===")
    s.sendall(b"1\r")
    time.sleep(3)
    out.append("=== BUFFER AFTER ATTACH (tail) ===")
    out.append(drain(s, timeout=2.0)[-800:])
    out.append(f"=== TYPE: {line} ===")
    s.sendall(line.encode() + b"\r")
    time.sleep(8)
    out.append("=== OUTPUT AFTER TYPE (8s) ===")
    out.append(drain(s, timeout=3.0))
except Exception as e:
    out.append(f"\nError: {e}")
finally:
    s.close()

text = "\n".join(out)
with open(outfile, "w", encoding="utf-8") as f:
    f.write(text)
print("written", len(text), "chars to", outfile)
