#!/usr/bin/env python3
"""telnet_reboot.py — break the running program and REBOOT the kOS CPU.

Stage 1 of the v0.8.2 activation: attach, IAC IP (ctrl-C, releases the
running executor back to the prompt), type REBOOT. — boot.ks then
auto-runs: copypath 0:/executor.ks -> 1:/ and `run executor.`

Safe only when the vessel is on the pad (PRELAUNCH, throttle 0,
steering NONE): breaking the program releases all steering locks.
"""
import socket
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


out = []
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(5)
try:
    s.connect((HOST, PORT))
    time.sleep(1)
    drain(s)  # attach menu

    out.append("=== ATTACH CPU 1 ===")
    s.sendall(b"1\r")
    time.sleep(3)
    out.append(drain(s, timeout=2.0)[:600])

    out.append("=== IAC IP (break running executor) ===")
    s.sendall(b"\xff\xf4")
    time.sleep(2)
    out.append(drain(s, timeout=1.5)[:600])

    out.append("=== REBOOT. ===")
    s.sendall(b"REBOOT.\r")
    time.sleep(4)
    out.append(drain(s, timeout=3.0)[:600])
except Exception as e:
    out.append(f"\nError: {e}")
finally:
    s.close()

text = "\n".join(out)
with open("scripts/reboot_output.txt", "w", encoding="utf-8") as f:
    f.write(text)
print(text)
