"""
Minimal telnet client for the kOS telnet server.

Implements just enough of RFC 854/857/858/1073/1091 to talk to kOS:
- Filters IAC negotiation bytes from the data stream
- Responds to DO/DONT/WILL/WONT negotiation
- Identifies as XTERM terminal type
- Reports terminal size via NAWS

Python 3.13 removed telnetlib, hence this ~150-line replacement.
Reference: doc/source/general/telnet.rst in KSP-KOS/KOS
"""

import socket
import struct

# Telnet protocol bytes
IAC = 255       # Interpret As Command
DONT = 254
DO = 253
WONT = 252
WILL = 251
SB = 250        # Subnegotiation Begin
SE = 240        # Subnegotiation End

# Telnet options
OPT_ECHO = 1
OPT_SUPPRESS_GO_AHEAD = 3
OPT_TERMINAL_TYPE = 24
OPT_NAWS = 31   # Negotiate About Window Size

# Terminal type subnegotiation
TTYPE_IS = 0
TTYPE_SEND = 1


class TelnetClient:
    """Minimal telnet client that speaks just enough protocol for kOS."""

    def __init__(self, host: str, port: int, term_type: str = "XTERM",
                 width: int = 200, height: int = 55, timeout: float = 10.0):
        self.host = host
        self.port = port
        self.term_type = term_type
        self.width = width
        self.height = height
        self.timeout = timeout
        self.sock: socket.socket | None = None
        self._iac_buffer = b""

    def connect(self) -> None:
        """Open the TCP connection and perform telnet negotiation."""
        self.sock = socket.create_connection(
            (self.host, self.port), timeout=self.timeout
        )
        self.sock.settimeout(self.timeout)
        self._negotiate()

    def close(self) -> None:
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def _negotiate(self) -> None:
        """Respond to initial IAC negotiation from the server.

        kOS sends a burst of DO/DONT/WILL/WONT commands on connect.
        We accept everything and identify as XTERM.
        """
        # Wait briefly for the server's opening negotiation
        self.sock.settimeout(2.0)
        try:
            data = self.sock.recv(4096)
            self._process_iac(data)
        except socket.timeout:
            pass
        finally:
            self.sock.settimeout(self.timeout)

        # Proactively send our terminal type and size
        self._send_term_type()
        self._send_naws()

    def _process_iac(self, data: bytes) -> bytes:
        """Process raw bytes, extracting and responding to IAC sequences.

        Returns the non-IAC data bytes.
        """
        result = b""
        i = 0
        data = self._iac_buffer + data
        self._iac_buffer = b""

        while i < len(data):
            if data[i] != IAC:
                result += bytes([data[i]])
                i += 1
                continue

            # IAC found — need at least 2 more bytes
            if i + 1 >= len(data):
                self._iac_buffer = data[i:]
                break

            cmd = data[i + 1]

            if cmd == IAC:
                # Escaped 255 — literal 255 byte
                result += bytes([IAC])
                i += 2
            elif cmd in (DO, DONT, WILL, WONT):
                # 3-byte negotiation
                if i + 2 >= len(data):
                    self._iac_buffer = data[i:]
                    break
                opt = data[i + 2]
                self._handle_negotiation(cmd, opt)
                i += 3
            elif cmd == SB:
                # Subnegotiation — find the SE
                se_idx = data.find(bytes([IAC, SE]), i + 2)
                if se_idx == -1:
                    self._iac_buffer = data[i:]
                    break
                self._handle_subnegotiation(data[i + 2:se_idx])
                i = se_idx + 2
            else:
                # 2-byte command
                i += 2

        return result

    def _handle_negotiation(self, cmd: int, opt: int) -> None:
        """Respond to DO/DONT/WILL/WONT for a given option."""
        if cmd == DO:
            # Server asks us to enable an option — accept all
            self._send_bytes(bytes([IAC, WILL, opt]))
        elif cmd == DONT:
            self._send_bytes(bytes([IAC, WONT, opt]))
        elif cmd == WILL:
            # Server says it will enable an option — accept all
            self._send_bytes(bytes([IAC, DO, opt]))
        elif cmd == WONT:
            self._send_bytes(bytes([IAC, DONT, opt]))

    def _handle_subnegotiation(self, data: bytes) -> None:
        """Handle subnegotiation (e.g., terminal type query)."""
        if len(data) < 2:
            return
        opt = data[0]
        if opt == OPT_TERMINAL_TYPE and len(data) >= 2 and data[1] == TTYPE_SEND:
            self._send_term_type()

    def _send_term_type(self) -> None:
        """Send our terminal type as XTERM."""
        payload = bytes([IAC, SB, OPT_TERMINAL_TYPE, TTYPE_IS])
        payload += self.term_type.encode("ascii")
        payload += bytes([IAC, SE])
        self._send_bytes(payload)

    def _send_naws(self) -> None:
        """Send terminal size via NAWS (RFC 1073)."""
        payload = bytes([IAC, SB, OPT_NAWS])
        payload += struct.pack("!HH", self.width, self.height)
        payload += bytes([IAC, SE])
        self._send_bytes(payload)

    def _send_bytes(self, data: bytes) -> None:
        if self.sock:
            self.sock.sendall(data)

    def send(self, text: str) -> None:
        """Send text data (not IAC commands) to the server."""
        data = text.encode("ascii", errors="replace")
        # Escape any 255 bytes
        data = data.replace(bytes([IAC]), bytes([IAC, IAC]))
        self._send_bytes(data)

    def send_line(self, text: str) -> None:
        """Send a line of text followed by CR+LF."""
        self.send(text + "\r\n")

    def recv(self, bufsize: int = 4096) -> bytes:
        """Receive data, filtering out IAC negotiation bytes.

        Returns only the printable data bytes.
        """
        if not self.sock:
            raise ConnectionError("Not connected")
        raw = self.sock.recv(bufsize)
        if not raw:
            raise ConnectionError("Connection closed by server")
        return self._process_iac(raw)

    def recv_available(self) -> bytes:
        """Non-blocking read of all available data."""
        if not self.sock:
            return b""
        self.sock.setblocking(False)
        chunks = b""
        try:
            while True:
                chunk = self.sock.recv(4096)
                if not chunk:
                    break
                chunks += chunk
        except (BlockingIOError, socket.timeout):
            pass
        finally:
            self.sock.setblocking(True)
            self.sock.settimeout(self.timeout)
        if chunks:
            return self._process_iac(chunks)
        return b""
