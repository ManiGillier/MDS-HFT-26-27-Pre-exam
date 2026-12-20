// t_parse.ks — validate kOS suffixes needed by executor command handling.
// Run manually: run t_parse.
// WARNING: test functions are defined but NEVER called (compile-check only).
// Nothing is staged, no locks are taken.

SET s TO "STAGE abc123".
SET t TO s:SPLIT(" ").
PRINT "split_len=" + t:LENGTH.
PRINT "split_0=" + t[0].
PRINT "split_1=" + t[1].
PRINT "upper=" + t[0]:TOUPPER.

SET ni TO "90".
SET nd TO "0.5".
SET nn TO "-10".
SET nb TO "xy".
PRINT "num_int=" + ni:TONUMBER(-1).
PRINT "num_dec=" + nd:TONUMBER(-1).
PRINT "num_neg=" + nn:TONUMBER(-999).
PRINT "num_bad=" + nb:TONUMBER(-999).

SET d TO LIST().
d:ADD("abc123").
IF d:INDEXOF("abc123") >= 0 {
    PRINT "dedup_seen=yes".
} ELSE {
    PRINT "dedup_seen=no".
}
IF d:INDEXOF("zzz999") >= 0 {
    PRINT "dedup_other=yes".
} ELSE {
    PRINT "dedup_other=no".
}
d:REMOVE(0).
PRINT "after_remove_len=" + d:LENGTH.

SET sub TO "abcdef".
PRINT "substr=" + sub:SUBSTRING(0, 3).

// Compile-only checks: defined but NEVER called.
FUNCTION testStage {
    STAGE.
}
FUNCTION testLock {
    LOCK THROTTLE TO 0.5.
}
FUNCTION testSteer {
    LOCK STEERING TO "kill".
}
FUNCTION testElseIf {
    PARAMETER x.
    IF x = 1 {
        PRINT "one".
    } ELSE IF x = 2 {
        PRINT "two".
    } ELSE {
        PRINT "other".
    }
}

PRINT "PARSE TEST DONE".
