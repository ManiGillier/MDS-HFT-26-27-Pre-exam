import socket, time, sys

def filter_iac(data):
    filtered = bytearray()
    i = 0
    while i < len(data):
        if data[i] == 0xFF:
            i += 2
            if i < len(data) and data[i-1] in (0xFB, 0xFC, 0xFD, 0xFE):
                i += 1
        else:
            filtered.append(data[i])
            i += 1
    return bytes(filtered)

def drain(s, timeout=1.0):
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

def send(s, cmd, wait=2.0):
    s.sendall(cmd.encode() + b"\r")
    time.sleep(wait)
    return drain(s, timeout=1.5)

s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(5)
out = []
try:
    s.connect(("127.0.0.1", 5410))
    time.sleep(1)
    drain(s)  # Menu

    out.append("=== ATTACH ===")
    r = send(s, "1", wait=2.0)
    out.append(r[:500])

    out.append("=== COPYPATH ===")
    r = send(s, 'copypath("0:/executor.ks", "1:/executor.ks").', wait=2.0)
    out.append(r[:500])

    out.append("=== RUN ===")
    r = send(s, "run executor.", wait=6.0)
    out.append(r[:2000])

    # Capture telemetry for 5 seconds
    out.append("=== TELEMETRY (5s) ===")
    time.sleep(5)
    r = drain(s, timeout=3.0)
    out.append(r[:3000])

    with open("probe_output.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    print("OK")
except Exception as e:
    with open("probe_output.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(out) + f"\n\nError: {e}")
    print(f"Error: {e}")
finally:
    s.close()
