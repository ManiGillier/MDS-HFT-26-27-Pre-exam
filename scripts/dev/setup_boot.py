import socket, time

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
    drain(s)

    s.sendall(b"1\r")
    time.sleep(3)
    drain(s, timeout=2.0)

    # Copy boot.ks to volume
    out.append("=== COPY BOOT ===")
    out.append(send(s, 'copypath("0:/boot.ks", "1:/boot.ks").', wait=2.0)[:300])

    # Copy executor.ks to volume (with boot field)
    out.append("=== COPY EXECUTOR ===")
    out.append(send(s, 'copypath("0:/executor.ks", "1:/executor.ks").', wait=2.0)[:300])

    # Set boot filename
    out.append("=== SET BOOTFILENAME ===")
    out.append(send(s, 'SET CORE:BOOTFILENAME TO "boot.ks".', wait=2.0)[:300])

    # Verify boot filename
    out.append("=== VERIFY BOOTFILENAME ===")
    out.append(send(s, "PRINT CORE:BOOTFILENAME.", wait=2.0)[:300])

    # List volume
    out.append("=== LIST VOLUME ===")
    out.append(send(s, "list files.", wait=2.0)[:600])

    # Start executor
    out.append("=== RUN EXECUTOR ===")
    out.append(send(s, "run executor.", wait=5.0)[:1500])

    with open("probe_output.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    print("OK")
except Exception as e:
    with open("probe_output.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(out) + f"\n\nError: {e}")
    print(f"Error: {e}")
finally:
    s.close()
