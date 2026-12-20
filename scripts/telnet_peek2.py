#!/usr/bin/env python3
"""telnet_peek2.py — attach with the bridge's TelnetClient and capture.

Usage: python telnet_peek2.py [seconds] [outfile] [line-to-type]
If a line is given, it is typed (paced) after attach and output captured.
"""
import sys
import time

sys.path.insert(0, "bridge")
from telnet_client import TelnetClient  # noqa: E402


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


seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 6.0
outfile = sys.argv[2] if len(sys.argv) > 2 else "scripts/peek3_output.txt"
line = sys.argv[3] if len(sys.argv) > 3 else None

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
    out.append("=== BUFFER AT ATTACH (tail) ===")
    out.append(drain(c, 1.0)[-600:])
    if line:
        out.append(f"=== TYPE: {line} ===")
        type_line(c, line)
        out.append("=== OUTPUT ===")
        out.append(drain(c, seconds))
    else:
        out.append("=== LIVE CAPTURE ===")
        out.append(drain(c, seconds))
except Exception as e:
    out.append(f"\nError: {e}")
finally:
    try:
        c.close()
    except Exception:
        pass

text = "\n".join(out)
with open(outfile, "w", encoding="utf-8") as f:
    f.write(text)
print("written", len(text), "chars to", outfile)
