#!/usr/bin/env python3
"""telnet_verify.py — version verification + executor restart.

1. Attach (proper client), IAC IP break the running executor.
2. PRINT tSurfTrack. — exists only in v0.8.2 (version proof).
3. run executor. — restart; capture the banner live.
Safe on the pad: no steering locks are active (steering NONE).
"""
import sys
import time

sys.path.insert(0, "bridge")
from telnet_client import TelnetClient  # noqa: E402

IAC_IP = bytes([255, 244])


def drain(c: TelnetClient, seconds: float) -> str:
    end = time.time() + seconds
    chunks = b""
    while time.time() < end:
        try:
            data = c.recv_available()
            if data:
                chunks += data
        except Exception:
            break
        time.sleep(0.2)
    return chunks.decode("utf-8", errors="replace")


def type_line(c: TelnetClient, line: str, char_delay: float = 0.02) -> None:
    for ch in line:
        c.send(ch)
        time.sleep(char_delay)
    c.send("\r")


out = []
c = TelnetClient("127.0.0.1", 5410)
try:
    c.connect()
    time.sleep(1)
    drain(c, 1.5)  # menu
    c.send("1")
    time.sleep(0.3)
    c.send("\r")
    time.sleep(5)
    drain(c, 1.0)  # attach buffer

    out.append("=== IAC IP ===")
    c._send_bytes(IAC_IP)
    out.append(drain(c, 3.0)[-300:])

    out.append("=== PRINT tSurfTrack. ===")
    type_line(c, "PRINT tSurfTrack.")
    out.append(drain(c, 3.0)[-300:])

    out.append("=== run executor. ===")
    type_line(c, "run executor.")
    out.append(drain(c, 6.0)[:1500])
except Exception as e:
    out.append(f"\nError: {e}")
finally:
    try:
        c.close()
    except Exception:
        pass

text = "\n".join(out)
with open("scripts/verify_output.txt", "w", encoding="utf-8") as f:
    f.write(text)
print("written", len(text), "chars")
