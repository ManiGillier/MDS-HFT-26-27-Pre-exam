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
CSI_PATTERN = re.compile(r"\x1b\[[0-9;]*[A-Za-z~]")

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

    Handles:
    - Split lines across TCP packet boundaries
    - XTERM escape sequence stripping
    - CR/LF line termination
    - Sentinel-framed telemetry extraction
    """

    def __init__(self):
        self._buffer = ""
        self.stats = ParseStats()

    def feed(self, data: bytes) -> list[ParsedLine]:
        """Feed raw bytes, get back any complete parsed lines."""
        text = data.decode("utf-8", errors="replace")
        self._buffer += text

        lines: list[ParsedLine] = []
        while "\n" in self._buffer:
            raw_line, self._buffer = self._buffer.split("\n", 1)
            raw_line = raw_line.rstrip("\r")
            parsed = self._parse_line(raw_line)
            if parsed:
                lines.append(parsed)

        return lines

    def flush(self) -> list[ParsedLine]:
        """Flush any remaining buffered content as a final line."""
        if not self._buffer:
            return []
        raw_line = self._buffer.rstrip("\r")
        self._buffer = ""
        parsed = self._parse_line(raw_line)
        return [parsed] if parsed else []

    def _parse_line(self, raw_line: str) -> ParsedLine | None:
        """Parse a single raw line into a ParsedLine."""
        self.stats.lines_total += 1
        clean = strip_escape_sequences(raw_line).strip()

        if not clean:
            return None

        parsed = ParsedLine(raw=raw_line, clean=clean)

        # Check for telemetry frame
        telemetry = extract_telemetry_json(clean)
        if telemetry is not None:
            parsed.is_telemetry = True
            parsed.telemetry = telemetry
            self.stats.telemetry_frames += 1
            return parsed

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
            return parsed

        # Check if it looks like a garbled telemetry frame
        if TELEM_START in clean or TELEM_END in clean:
            self.stats.garbled_lines += 1
            return parsed

        # Otherwise it's console noise
        self.stats.noise_lines += 1
        return parsed
