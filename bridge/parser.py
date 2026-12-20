"""
Terminal stream parser for kOS telnet output.

Strips XTERM/VT100 escape sequences and extracts sentinel-framed
telemetry lines (<<< {json} >>>) from the raw terminal stream.

Reference: doc/source/general/telnet.rst in KSP-KOS/KOS
"""

import json
import re
from dataclasses import dataclass, field


# XTERM/VT100 escape sequences used by kOS (from telnet.rst):
#   ESC [ H              — move to home (upper left)
#   ESC [ F              — move to end of line
#   ESC [ row ; col H    — teleport cursor
#   ESC [ 2 J            — clear screen
#   ESC [ S              — scroll up
#   ESC [ T              — scroll down
#   ESC [ K              — delete left of cursor
#   ESC [ 1 K            — delete at cursor right
#   ESC [ 8 ; h ; w t    — resize screen (XTERM)
#   ESC ] 2 ; title BEL  — set window title (XTERM)
#   ESC [ A/B/C/D        — cursor up/down/right/left
#   ESC [ 1~ 4~ 3~ 5~ 6~ — home/end/delete/pageup/pagedown

# Match CSI sequences: ESC [ <params> <final-byte>
# Params can include digits, semicolons, and ? (for private modes like ?47h)
CSI_PATTERN = re.compile(r"\x1b\[[0-9;?]*[A-Za-z@~]")

# Match OSC sequences: ESC ] <text> BEL
OSC_PATTERN = re.compile(r"\x1b\][^\x07]*\x07")

# Match any remaining ESC sequences (2-byte)
ESC_PATTERN = re.compile(r"\x1b.")

# Sentinel framing
TELEM_START = "<<<"
TELEM_END = ">>>"


@dataclass
class ParseStats:
    """Counters for parser diagnostics."""
    lines_total: int = 0
    telemetry_frames: int = 0
    garbled_lines: int = 0
    noise_lines: int = 0
    checksum_failures: int = 0


@dataclass
class ParsedLine:
    """A single parsed line from the terminal stream."""
    raw: str
    clean: str
    is_telemetry: bool = False
    telemetry: dict | None = None
    is_ack: bool = False
    ack_id: str | None = None
    is_nak: bool = False
    nak_id: str | None = None
    nak_reason: str | None = None


def strip_escape_sequences(text: str) -> str:
    """Remove XTERM/VT100 escape sequences from text."""
    text = OSC_PATTERN.sub("", text)
    text = CSI_PATTERN.sub("", text)
    text = ESC_PATTERN.sub("", text)
    # Remove other control chars except \r \n \t
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text)
    return text


def extract_telemetry_json(clean_line: str) -> dict | None:
    """Extract JSON from a <<< ... >>> framed line.

    Returns the parsed dict, or None if the line is not a valid
    telemetry frame.
    """
    start = clean_line.find(TELEM_START)
    if start == -1:
        return None
    end = clean_line.find(TELEM_END, start + len(TELEM_START))
    if end == -1:
        return None

    json_str = clean_line[start + len(TELEM_START):end].strip()
    if not json_str:
        return None

    try:
        return json.loads(json_str)
    except json.JSONDecodeError:
        return None


def parse_ack(clean_line: str) -> tuple[str, str] | None:
    """Parse an ACK or NAK line.

    Returns (kind, cmd_id, reason) where kind is 'ACK' or 'NAK'.
    Returns None if the line is not an ACK/NAK.
    """
    stripped = clean_line.strip()
    if stripped.startswith("ACK "):
        parts = stripped.split(None, 1)
        return ("ACK", parts[1].strip() if len(parts) > 1 else "", None)
    if stripped.startswith("NAK "):
        parts = stripped.split(None, 2)
        cmd_id = parts[1] if len(parts) > 1 else "?"
        reason = parts[2] if len(parts) > 2 else ""
        return ("NAK", cmd_id, reason)
    return None


class LineAssembler:
    """Assembles bytes from the telnet stream into clean lines.

    kOS positions terminal text with cursor-move escape sequences
    (ESC [ row ; col H) instead of CR/LF newlines. Telemetry lines
    also wrap at the terminal width mid-JSON. This assembler:
    1. Accumulates raw text in a buffer
    2. Strips escape sequences from the buffer
    3. Extracts sentinel-framed data (<<< ... >>>) from the cleaned text
    4. Treats cursor-move sequences as line separators for noise lines
    """

    def __init__(self):
        self._buffer = ""
        self.stats = ParseStats()

    def feed(self, data: bytes) -> list[ParsedLine]:
        """Feed raw bytes, get back any complete parsed lines."""
        text = data.decode("utf-8", errors="replace")
        self._buffer += text

        # Prevent unbounded buffer growth — keep last 64KB
        if len(self._buffer) > 65536:
            self._buffer = self._buffer[-65536:]

        lines: list[ParsedLine] = []

        # First, extract any complete telemetry frames from the buffer.
        # We search the RAW buffer (with escapes) for <<< and >>> sentinels,
        # then clean only the extracted portion. This handles JSON that
        # wraps across terminal lines with cursor-move sequences.
        while True:
            start = self._buffer.find(TELEM_START)
            if start == -1:
                break
            end = self._buffer.find(TELEM_END, start + len(TELEM_START))
            if end == -1:
                # Incomplete frame — wait for more data.
                # But if the buffer is getting large, the frame may be garbled.
                if len(self._buffer) - start > 8192:
                    # Frame too long — probably garbled. Skip past <<<.
                    self.stats.garbled_lines += 1
                    self._buffer = self._buffer[start + len(TELEM_START):]
                    continue
                break

            raw_frame = self._buffer[start:end + len(TELEM_END)]
            # Remove everything up to and including this frame
            self._buffer = self._buffer[end + len(TELEM_END):]

            clean_frame = strip_escape_sequences(raw_frame)
            telemetry = extract_telemetry_json(clean_frame)
            if telemetry is not None:
                parsed = ParsedLine(raw=raw_frame, clean=clean_frame)
                parsed.is_telemetry = True
                parsed.telemetry = telemetry
                self.stats.telemetry_frames += 1
                lines.append(parsed)
            else:
                self.stats.garbled_lines += 1
                parsed = ParsedLine(raw=raw_frame, clean=clean_frame)
                lines.append(parsed)

        # Now process any remaining buffer content as potential noise lines.
        # Split on newlines OR cursor-move sequences (which kOS uses as line breaks).
        # We only do this for content BEFORE the next <<< sentinel.
        next_sentinel = self._buffer.find(TELEM_START)
        noise_text = self._buffer[:next_sentinel] if next_sentinel != -1 else self._buffer

        if noise_text:
            # Split on \n, \r, or cursor-move sequences
            parts = re.split(r'[\r\n]+|\x1b\[\d+;\d+H', noise_text)
            for part in parts:
                clean = strip_escape_sequences(part).strip()
                if not clean:
                    continue
                # Skip pure escape sequence remnants
                if clean.startswith('[') and len(clean) < 10:
                    continue
                self.stats.lines_total += 1
                parsed = ParsedLine(raw=part, clean=clean)

                # Check for ACK/NAK
                ack_result = parse_ack(clean)
                if ack_result:
                    kind, cmd_id, reason = ack_result
                    if kind == "ACK":
                        parsed.is_ack = True
                        parsed.ack_id = cmd_id
                    else:
                        parsed.is_nak = True
                        parsed.nak_id = cmd_id
                        parsed.nak_reason = reason
                    lines.append(parsed)
                    continue

                # Check for garbled telemetry (sentinel without valid JSON)
                if TELEM_START in clean or TELEM_END in clean:
                    self.stats.garbled_lines += 1
                    lines.append(parsed)
                    continue

                self.stats.noise_lines += 1
                lines.append(parsed)

            # Remove processed noise from buffer, keep from last sentinel onward
            if next_sentinel != -1:
                self._buffer = self._buffer[next_sentinel:]
            else:
                # Keep only the last partial line (might be incomplete)
                last_partial = parts[-1] if parts else ""
                self._buffer = last_partial

        return lines

    def flush(self) -> list[ParsedLine]:
        """Flush any remaining buffered content as a final line."""
        if not self._buffer:
            return []
        raw_line = self._buffer
        self._buffer = ""
        clean = strip_escape_sequences(raw_line).strip()
        if not clean:
            return []
        parsed = ParsedLine(raw=raw_line, clean=clean)
        telemetry = extract_telemetry_json(clean)
        if telemetry is not None:
            parsed.is_telemetry = True
            parsed.telemetry = telemetry
            self.stats.telemetry_frames += 1
        return [parsed]
