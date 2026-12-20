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
    ack_dup: bool = False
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


CMD_ID_RE = re.compile(r"^[0-9a-fA-F]{8}$")


def parse_ack(clean_line: str) -> tuple[str, str, str | None, bool] | None:
    """Parse an ACK or NAK line.

    Formats (PLAN.md 4.2 + executor):
      ACK <cmdId>        — applied
      ACK <cmdId> DUP    — redelivery deduped by the executor
      NAK <cmdId> <reason> / NAK ? <reason>

    Returns (kind, cmd_id, reason, dup) or None if the line is not a
    well-formed ACK/NAK. cmdId must be 8 hex chars (or '?' for NAK) so
    partial/glueed text is not misparsed as an ACK.
    """
    stripped = clean_line.strip()
    if stripped.startswith("ACK "):
        parts = stripped.split()
        if len(parts) < 2 or not CMD_ID_RE.match(parts[1]):
            return None
        dup = len(parts) >= 3 and parts[2].upper() == "DUP"
        return ("ACK", parts[1], None, dup)
    if stripped.startswith("NAK "):
        parts = stripped.split(None, 2)
        if len(parts) < 2:
            return None
        cmd_id = parts[1]
        if cmd_id != "?" and not CMD_ID_RE.match(cmd_id):
            return None
        reason = parts[2].strip() if len(parts) > 2 else ""
        return ("NAK", cmd_id, reason, False)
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

        # 1. Extract complete telemetry frames. Any content BEFORE a
        # frame's <<< sentinel is processed as noise first — ACKs can
        # sit between two telemetry frames and must not be swallowed.
        while True:
            start = self._buffer.find(TELEM_START)
            if start == -1:
                break
            if start > 0:
                pre, self._buffer = self._buffer[:start], self._buffer[start:]
                lines.extend(self._process_noise(pre))
                continue
            end = self._buffer.find(TELEM_END, len(TELEM_START))
            if end == -1:
                # Incomplete frame — wait for more data.
                # But if the buffer is getting large, the frame may be garbled.
                if len(self._buffer) > 8192:
                    self.stats.garbled_lines += 1
                    self._buffer = self._buffer[len(TELEM_START):]
                    continue
                break

            raw_frame = self._buffer[:end + len(TELEM_END)]
            self._buffer = self._buffer[end + len(TELEM_END):]

            clean_frame = strip_escape_sequences(raw_frame)
            telemetry = extract_telemetry_json(clean_frame)
            parsed = ParsedLine(raw=raw_frame, clean=clean_frame)
            if telemetry is not None:
                parsed.is_telemetry = True
                parsed.telemetry = telemetry
                self.stats.telemetry_frames += 1
            else:
                self.stats.garbled_lines += 1
            lines.append(parsed)

        # 2. Remaining buffer holds no complete frame.
        if not self._buffer:
            return lines

        next_sentinel = self._buffer.find(TELEM_START)
        if next_sentinel != -1:
            # Incomplete frame pending: process preceding noise, keep
            # the partial frame in the buffer for the next feed.
            pre, self._buffer = self._buffer[:next_sentinel], self._buffer[next_sentinel:]
            if pre:
                lines.extend(self._process_noise(pre))
            return lines

        # 3. Pure noise: process everything up to the last line
        # separator; retain the trailing incomplete line (it may grow
        # into an ACK or a <<< sentinel on the next feed).
        last_sep = -1
        for m in re.finditer(r'[\r\n]+|\x1b\[[0-9;?]*[A-Za-z@~]', self._buffer):
            last_sep = m.end()
        if last_sep > 0:
            head, self._buffer = self._buffer[:last_sep], self._buffer[last_sep:]
            lines.extend(self._process_noise(head))

        # If the retained tail is already a complete ACK/NAK, emit it
        # now rather than waiting for a separator that may never come
        # (avoids both stalls and duplicate emissions on the next feed).
        if self._buffer:
            clean_tail = strip_escape_sequences(self._buffer).strip()
            if parse_ack(clean_tail) is not None:
                lines.extend(self._process_noise(self._buffer))
                self._buffer = ""

        return lines

    def _process_noise(self, text: str) -> list[ParsedLine]:
        """Split noise text into lines; detect ACK/NAK; count stats."""
        lines: list[ParsedLine] = []
        # Split on newlines OR any CSI cursor-move sequence (kOS uses
        # these as line breaks; ESC[row;colH, ESC[H, etc.). Using the
        # full CSI pattern prevents ACK text glued to adjacent noise
        # from being missed.
        for part in re.split(r'[\r\n]+|\x1b\[[0-9;?]*[A-Za-z@~]', text):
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
                kind, cmd_id, reason, dup = ack_result
                if kind == "ACK":
                    parsed.is_ack = True
                    parsed.ack_id = cmd_id
                    parsed.ack_dup = dup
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
