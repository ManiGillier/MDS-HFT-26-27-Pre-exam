#!/usr/bin/env python3
"""telnet_reboot2.py — break the running executor and REBOOT the CPU,
using the bridge's proven TelnetClient (proper negotiation, paced typing).

Safe only on the pad (PRELAUNCH, throttle 0, steering NONE).
After REBOOT, boot.ks auto-runs: copypath 0:/executor.ks -> 1:/ + run.
"""
import sys
import time

sys.path.insert(0, "bridge")
from telnet_client import TelnetClient  # noqa: E402

IAC_IP = bytes([255, 244])  # telnet Interrupt Process = ctrl-C


def drain(c: TelnetClient, seconds: float) -> str:
    """Collect everything received during `seconds`."""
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
    """Type a line the way the bridge does: paced chars + CR only."""
    for ch in line:
        c.send(ch)
        time.sleep(char_delay)
    c.send("\r")


out = []
c = TelnetClient("127.0.0.1", 5410)
try:
    c.connect()
    time.sleep(1)
    out.append("=== MENU ===")
    out.append(drain(c, 2.0)[:400])

    out.append("=== ATTACH 1 ===")
    c.send("1")
    time.sleep(0.3)
    c.send("\r")
    time.sleep(5)
    out.append(drain(c, 2.0)[-400:])

    out.append("=== IAC IP (break executor) ===")
    c._send_bytes(IAC_IP)
    out.append(drain(c, 3.0)[-400:])

    out.append("=== TYPE REBOOT. ===")
    type_line(c, "REBOOT.")
    out.append(drain(c, 5.0)[-400:])
except Exception as e:
    out.append(f"\nError: {e}")
finally:
    try:
        c.close()
    except Exception:
        pass

text = "\n".join(out)
with open("scripts/reboot2_output.txt", "w", encoding="utf-8") as f:
    f.write(text)
print("written", len(text), "chars")
