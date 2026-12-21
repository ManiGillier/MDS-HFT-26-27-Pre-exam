"""Extract screenshot frames from docs/media/demo.mp4 at user-given
timestamps (2026-12-21). Runs inside a python:3.13-slim container with
imageio-ffmpeg (the host has no ffmpeg installed).

Usage (from Git Bash, repo root):
  docker run --rm -v "D:/programmation/projets/PVL/kmc:/kmc" \
    python:3.13-slim sh -c "pip install -q imageio-ffmpeg && python /kmc/scripts/dev/extract_frames.py"

Each shot falls back a few seconds earlier if the exact timestamp is
past the end of the video or lands on a black frame.
"""
import os
import subprocess
import sys

import imageio_ffmpeg

MEDIA = "/kmc/docs/media"
SRC = os.path.join(MEDIA, "demo.mp4")
FF = imageio_ffmpeg.get_ffmpeg_exe()

# (timestamp in demo.mp4, output filename) — descriptions from the user:
SHOTS = [
    ("00:18", "pfd-liftoff.png"),               # liftoff, full PFD visible
    ("01:08", "staging-boosters.png"),           # booster staging
    ("01:34", "chaos-ack-loss-retry.png"),       # 50% ACK lost, first retry
    ("02:07", "superseded.png"),                 # first SUPERSEDED row
    ("05:03", "circularization-prograde.png"),   # circularization via prograde
    ("06:46", "drop-next-cmd-failed.png"),       # drop next cmd x5 = FAIL
    ("07:13", "deorbit-capsule-separation.png"), # deorbit + capsule separation
    ("08:16", "descent-profile-parachutes.png"), # parachutes + descent profile
    ("10:02", "landed.png"),                     # landed
]


def to_seconds(ts: str) -> int:
    total = 0
    for part in ts.split(":"):
        total = total * 60 + int(part)
    return total


def main() -> int:
    failed = []
    for ts, name in SHOTS:
        out = os.path.join(MEDIA, name)
        ok = False
        for delta in (0, -3, -6, -10, -15, -20):
            t = max(0, to_seconds(ts) + delta)
            seek = f"{t // 3600:02d}:{(t % 3600) // 60:02d}:{t % 60:02d}"
            r = subprocess.run(
                [FF, "-y", "-ss", seek, "-i", SRC, "-frames:v", "1", out],
                capture_output=True, text=True)
            if (r.returncode == 0 and os.path.exists(out)
                    and os.path.getsize(out) > 10000):
                print(f"OK   {ts} -> {name} (seek {seek}, "
                      f"{os.path.getsize(out)} bytes)")
                ok = True
                break
        if not ok:
            failed.append((ts, name))
            print(f"FAIL {ts} -> {name}")
    if failed:
        print(f"{len(failed)} frame(s) failed: {failed}")
        return 1
    print("ALL FRAMES EXTRACTED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
