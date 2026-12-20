"""Session-break detection tests (boot change + game-clock rewind).

Covers the boot-id collision case: revert/save load rewinds the game
clock, a new executor starts at a UT that rounds to the SAME boot id,
and the session break must still be detected via the ut decrease.
"""

import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

from session import detect_session_break, REWIND_TOLERANCE_S


def test_fresh_database_no_break():
    assert detect_session_break(None, "100", None, 100.0) is None
    print("PASS fresh database -> no break")


def test_boot_change_breaks():
    r = detect_session_break("100", "200", 150.0, 200.0)
    assert r is not None and "New boot" in r
    print("PASS boot id change -> break")


def test_same_boot_forward_ut_continues():
    assert detect_session_break("100", "100", 150.0, 151.0) is None
    # time warp: ut jumps far forward — still the same session
    assert detect_session_break("100", "100", 150.0, 10000.0) is None
    print("PASS same boot, ut forward (incl. warp) -> continue")


def test_same_boot_rewind_breaks():
    # the actual observed collision: boot 4780510, ut 4781491.7 -> 4780553.9
    r = detect_session_break("4780510", "4780510", 4781491.7, 4780553.9)
    assert r is not None and "rewind" in r.lower()
    print("PASS same boot, ut rewind -> break (boot-id collision)")


def test_rewind_within_tolerance_ignored():
    # jitter smaller than the tolerance must not trigger a reset
    assert detect_session_break(
        "100", "100", 150.0, 150.0 - REWIND_TOLERANCE_S + 0.1
    ) is None
    print("PASS rewind within tolerance -> continue")


def test_rewind_beyond_tolerance_breaks():
    assert detect_session_break(
        "100", "100", 150.0, 150.0 - REWIND_TOLERANCE_S - 0.1
    ) is not None
    print("PASS rewind beyond tolerance -> break")


def test_missing_ut_no_break():
    assert detect_session_break("100", "100", 150.0, None) is None
    assert detect_session_break("100", "100", None, 100.0) is None
    print("PASS missing ut/last_ut -> no rewind detection")


def test_boot_change_takes_priority_over_rewind():
    # normal revert: boot changes AND ut rewinds — report the boot change
    r = detect_session_break("100", "200", 500.0, 100.0)
    assert r is not None and "New boot" in r
    print("PASS boot change reported even when ut also rewound")


if __name__ == "__main__":
    test_fresh_database_no_break()
    test_boot_change_breaks()
    test_same_boot_forward_ut_continues()
    test_same_boot_rewind_breaks()
    test_rewind_within_tolerance_ignored()
    test_rewind_beyond_tolerance_breaks()
    test_missing_ut_no_break()
    test_boot_change_takes_priority_over_rewind()
    print("\nALL SESSION DETECTION TESTS PASSED")
