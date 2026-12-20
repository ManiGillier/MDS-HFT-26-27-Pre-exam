"""Session-break detection for telemetry ingestion.

A flight session is identified by the executor's `boot` id (the game
UT, rounded, at executor start). Two failure modes break that
identification:

1. Boot id change — a normal executor restart (CPU boot, new vessel):
   the id changes and the new session is obvious.
2. Boot id COLLISION — reverting a flight or loading a save rewinds
   the game clock (UT), so a new executor can start at a UT that
   rounds to the SAME boot id as the previous flight. The id alone
   cannot detect this; the giveaway is the game clock going backward
   (ut decreases) while the boot id stays the same.

detect_session_break() returns a human-readable reset reason when the
incoming sample starts a new session, or None when it continues the
current one. Pure function — no I/O, trivially unit-testable.
"""

# A ut decrease larger than this (seconds) is treated as a game-clock
# rewind. Normal play never moves UT backward and samples arrive ~1 Hz
# in order, so this tolerance only guards against jitter/reordering.
REWIND_TOLERANCE_S = 2.0


def detect_session_break(
    stored_boot: str | None,
    boot_str: str,
    last_ut: float | None,
    ut: float | None,
) -> str | None:
    """Return the reset reason if the sample starts a new session.

    stored_boot: boot id persisted from previous samples (None on a
        fresh database — nothing to break from).
    boot_str:    boot id of the incoming sample (string form).
    last_ut:     game UT of the previous ingested sample (None if
        unknown, e.g. just after a core-api restart with an empty DB).
    ut:          game UT of the incoming sample (None if absent).
    """
    if stored_boot is None:
        return None
    if stored_boot != boot_str:
        return f"New boot detected ({stored_boot} -> {boot_str})"
    if (
        last_ut is not None
        and ut is not None
        and ut < last_ut - REWIND_TOLERANCE_S
    ):
        return (
            f"Game clock rewind with unchanged boot id {boot_str} "
            f"(ut {last_ut} -> {ut}) — revert/save load with "
            f"boot-id collision"
        )
    return None
