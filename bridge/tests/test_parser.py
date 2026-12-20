"""Unit tests for the terminal stream parser."""

import json
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from parser import LineAssembler, strip_escape_sequences, extract_telemetry_json


def test_strip_csi_sequences():
    """CSI sequences (ESC [ ... ) are stripped."""
    assert strip_escape_sequences("\x1b[2J hello") == " hello"
    assert strip_escape_sequences("\x1b[H\x1b[2J") == ""
    assert strip_escape_sequences("\x1b[10;5Htext") == "text"
    assert strip_escape_sequences("\x1b[K\x1b[1K") == ""


def test_strip_osc_sequences():
    """OSC sequences (ESC ] ... BEL) are stripped."""
    assert strip_escape_sequences("\x1b]2;title\x07hello") == "hello"


def test_strip_cursor_movement():
    """Cursor movement sequences are stripped."""
    assert strip_escape_sequences("\x1b[A\x1b[B\x1b[C\x1b[D") == ""


def test_clean_line_passthrough():
    """Normal text passes through unchanged."""
    assert strip_escape_sequences("hello world") == "hello world"
    assert strip_escape_sequences("<<< {\"a\":1} >>>") == "<<< {\"a\":1} >>>"


def test_extract_telemetry_json():
    """Valid telemetry frames are extracted."""
    line = '<<< {"ut": 123.4, "alt_asl": 5678.9} >>>'
    result = extract_telemetry_json(line)
    assert result is not None
    assert result["ut"] == 123.4
    assert result["alt_asl"] == 5678.9


def test_extract_telemetry_with_surrounding_noise():
    """Telemetry frame surrounded by noise is still extracted."""
    line = 'some noise <<< {"ut": 1.0} >>> more noise'
    result = extract_telemetry_json(line)
    assert result is not None
    assert result["ut"] == 1.0


def test_extract_telemetry_invalid_json():
    """Invalid JSON in frame returns None."""
    line = "<<< {invalid json} >>>"
    assert extract_telemetry_json(line) is None


def test_extract_telemetry_no_frame():
    """Line without sentinels returns None."""
    assert extract_telemetry_json("just a normal line") is None
    assert extract_telemetry_json("<<< no end sentinel") is None


def test_line_assembler_simple():
    """Simple line assembly from bytes."""
    asm = LineAssembler()
    lines = asm.feed(b"hello\nworld\n")
    assert len(lines) == 2
    assert lines[0].clean == "hello"
    assert lines[1].clean == "world"


def test_line_assembler_split_across_feeds():
    """Lines split across TCP packets are reassembled."""
    asm = LineAssembler()
    lines1 = asm.feed(b"<<< {\"ut\":")
    assert len(lines1) == 0  # no complete line yet
    lines2 = asm.feed(b" 123.4} >>>\n")
    assert len(lines2) == 1
    assert lines2[0].is_telemetry
    assert lines2[0].telemetry["ut"] == 123.4


def test_line_assembler_with_xterm_escapes():
    """XTERM escapes are stripped during assembly."""
    asm = LineAssembler()
    # Simulate: clear screen, then print telemetry
    data = b"\x1b[2J\x1b[H<<< {\"ut\": 1.0} >>>\n"
    lines = asm.feed(data)
    assert len(lines) == 1
    assert lines[0].is_telemetry
    assert lines[0].telemetry["ut"] == 1.0


def test_line_assembler_crlf():
    """CRLF line endings are handled."""
    asm = LineAssembler()
    lines = asm.feed(b"line1\r\nline2\r\n")
    assert len(lines) == 2
    assert lines[0].clean == "line1"
    assert lines[1].clean == "line2"


def test_line_assembler_garbled_telemetry():
    """Garbled telemetry frames are counted."""
    asm = LineAssembler()
    # Incomplete frame that never closes — should be counted as garbled
    # when buffer exceeds the max frame size
    lines = asm.feed(b"<<< {broken json without end sentinel" + b"x" * 9000)
    assert asm.stats.garbled_lines >= 1


def test_parser_stats():
    """Parser statistics are tracked."""
    asm = LineAssembler()
    asm.feed(b"noise line\n")
    asm.feed(b"<<< {\"ut\":1.0} >>>")
    asm.feed(b"ACK abc12345\n")
    assert asm.stats.telemetry_frames == 1
    assert asm.stats.noise_lines >= 1


def test_line_assembler_ack():
    """ACK lines are parsed."""
    asm = LineAssembler()
    lines = asm.feed(b"ACK a1b2c3d4\n")
    assert len(lines) == 1
    assert lines[0].is_ack
    assert lines[0].ack_id == "a1b2c3d4"


def test_line_assembler_nak():
    """NAK lines are parsed."""
    asm = LineAssembler()
    lines = asm.feed(b"NAK e5f6a7b8 bad verb\n")
    assert len(lines) == 1
    assert lines[0].is_nak
    assert lines[0].nak_id == "e5f6a7b8"
    assert lines[0].nak_reason == "bad verb"


def test_line_assembler_realistic_session():
    """Simulate a realistic kOS terminal session."""
    asm = LineAssembler()
    # Simulate the attach menu + executor output with XTERM escapes
    session = (
        b"\x1b[2J\x1b[H"
        b"Terminal: type = XTERM, size = 80x24\r\n"
        b"____\r\n"
        b"  [1]   no    0     Randy Viewer (CX-4181())\r\n"
        b"Choose a CPU to attach to by typing a selection number\r\n"
        b">\r\n"
        b"\x1b[2J\x1b[H"
        b"KMC executor v0.1\r\n"
        b"<<< {\"ut\":101.2,\"alt_asl\":0.0,\"vel_orbit\":0.0} >>>\r\n"
        b"<<< {\"ut\":102.2,\"alt_asl\":10.5,\"vel_orbit\":50.2} >>>\r\n"
    )
    lines = asm.feed(session)
    telemetry_lines = [l for l in lines if l.is_telemetry]
    assert len(telemetry_lines) == 2
    assert telemetry_lines[0].telemetry["ut"] == 101.2
    assert telemetry_lines[1].telemetry["alt_asl"] == 10.5


def test_parser_stats():
    """Parser statistics are tracked."""
    asm = LineAssembler()
    asm.feed(b"noise line\n")
    asm.feed(b"<<< {\"ut\":1.0} >>>")
    asm.feed(b"ACK abc12345\n")
    assert asm.stats.telemetry_frames == 1
    assert asm.stats.noise_lines >= 1


def test_ack_dup_flag():
    """ACK <id> DUP is parsed with the dup flag (executor dedup signal)."""
    asm = LineAssembler()
    lines = asm.feed(b"ACK aa00000a DUP\n")
    acks = [l for l in lines if l.is_ack]
    assert len(acks) == 1
    assert acks[0].ack_id == "aa00000a"
    assert acks[0].ack_dup is True


def test_ack_without_dup_flag():
    """Plain ACK has dup=False."""
    asm = LineAssembler()
    lines = asm.feed(b"ACK aa00000b\n")
    acks = [l for l in lines if l.is_ack]
    assert len(acks) == 1
    assert acks[0].ack_dup is False


def test_ack_glued_to_noise_via_cursor_move():
    """ACK preceded by a cursor move (not CR/LF) is still detected.

    kOS positions text with CSI cursor moves; the split pattern must
    treat any CSI sequence as a line separator.
    """
    asm = LineAssembler()
    lines = asm.feed(b"some noise\x1b[5;1HACK bb000001\x1b[6;1Hmore noise\n")
    acks = [l for l in lines if l.is_ack]
    assert len(acks) == 1, f"expected 1 ACK, got {len(acks)}: {[l.clean for l in lines]}"
    assert acks[0].ack_id == "bb000001"


def test_ack_glued_after_echo():
    """ACK following typed-command echo on separate cursor rows."""
    asm = LineAssembler()
    # Echo of typed command, then executor's ACK on the next row
    data = b"ABORT cc000001\x1b[10;1HACK cc000001\r\n"
    lines = asm.feed(data)
    acks = [l for l in lines if l.is_ack]
    assert len(acks) == 1
    assert acks[0].ack_id == "cc000001"
    assert acks[0].ack_dup is False


def test_ack_split_across_feeds():
    """ACK split across two TCP segments reassembles via the buffer."""
    asm = LineAssembler()
    lines1 = asm.feed(b"ACK dd00000")
    acks1 = [l for l in lines1 if l.is_ack]
    assert len(acks1) == 0  # partial — not yet emitted
    lines2 = asm.feed(b"1\n")
    acks2 = [l for l in lines2 if l.is_ack]
    assert len(acks2) == 1
    assert acks2[0].ack_id == "dd000001"


def test_ack_invalid_id_rejected():
    """ACK with a non-8-hex id is not parsed (partial glue protection)."""
    asm = LineAssembler()
    lines = asm.feed(b"ACK abc\n")  # too short
    acks = [l for l in lines if l.is_ack]
    assert len(acks) == 0
    lines = asm.feed(b"ACK zzzzzzzzzzzzzzzzz\n")  # not hex
    acks = [l for l in lines if l.is_ack]
    assert len(acks) == 0


def test_nak_question_mark_id():
    """NAK ? <reason> (unparseable line) is accepted."""
    asm = LineAssembler()
    lines = asm.feed(b"NAK ? badline\n")
    naks = [l for l in lines if l.is_nak]
    assert len(naks) == 1
    assert naks[0].nak_id == "?"
    assert naks[0].nak_reason == "badline"


def test_ack_interleaved_with_telemetry():
    """ACK between two telemetry frames is extracted exactly once."""
    asm = LineAssembler()
    data = (
        b"<<< {\"ut\":1.0,\"met\":0.0} >>>\r\n"
        b"ACK ee000001\r\n"
        b"<<< {\"ut\":2.0,\"met\":1.0} >>>\r\n"
    )
    lines = asm.feed(data)
    telems = [l for l in lines if l.is_telemetry]
    acks = [l for l in lines if l.is_ack]
    assert len(telems) == 2
    assert len(acks) == 1
    assert acks[0].ack_id == "ee000001"


if __name__ == "__main__":
    # Run tests manually
    import traceback
    tests = [v for k, v in vars().items() if k.startswith("test_")]
    passed = 0
    failed = 0
    for t in tests:
        try:
            t()
            print(f"  PASS {t.__name__}")
            passed += 1
        except Exception:
            print(f"  FAIL {t.__name__}")
            traceback.print_exc()
            failed += 1
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
