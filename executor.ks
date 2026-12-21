// executor.ks — KMC telemetry producer + command executor
// Kerbal Space Program 1 + kOS
//
// Prints telemetry lines to the terminal on a 5 Hz gate (tTelemPeriod = 0.2 s,
// configurable below), framed as:
//   <<< {json} >>>
//
// Reads order lines typed into the terminal (by the bridge over telnet),
// draining the whole input buffer each frame for a fast round-trip:
//   <VERB> <cmdId> [args...]  + Enter
// Verbs: STAGE | ABORT (event, deduped by cmdId) | GUIDE | THROTTLE (state).
// Every order is answered with:
//   ACK <cmdId>  |  ACK <cmdId> DUP  |  NAK <cmdId> <reason>
//
// The bridge service parses these lines out of the telnet stream.
//
// Tested with: KSP 1.12.5 (build 03190) + kOS v1.6.0.1, validated 2026-12-20
// (full checklist: docs/validation.md)
// v0.9.0 flight-validated 2026-12-21: 23/23 commands ACKed; telemetry
// ~3.3 Hz effective (0.2 s gate — printTelemetry() itself is VM-bound).
// AI assistance: written by Mistral Vibe, validated in-game by human.
//
// NOTE: Kerboscript escapes quotes by DOUBLING them (""), not with
// backslashes. All variables use a "t" prefix to avoid clobbering
// kOS builtin readonly variables (status, alt, apo, peri, lat, lon,
// throttle, time, ship, stage, etc. are all reserved).

// --- configuration ---
// Telemetry period in seconds (0.2 = 5 Hz). The main loop runs every
// physics frame; the print is gated by this period. The effective rate
// is additionally bounded by printTelemetry() VM time (~0.3 s/print
// measured 2026-12-21, i.e. ~3.3 Hz). Note: at high time
// warp the frame rate itself collapses, so the effective rate drops
// regardless of this setting — keep warp low while commanding.
SET tTelemPeriod TO 0.2.

// --- state ---
SET tLastTelem TO TIME:SECONDS - tTelemPeriod.
SET tMissionStart TO TIME:SECONDS.

// --- command input state ---
SET tLine TO "".
SET tDedup TO LIST().
SET tSteerMode TO "NONE".
// Last commanded HEADING target — reported in telemetry so a reloaded
// UI can show the commanded values (not the mid-slew actual attitude).
SET tCmdH TO 0.
SET tCmdP TO 0.
SET tCmdR TO 0.
SET tShutdownPending TO FALSE.
// Surface-frame steering tracking. kOS re-evaluates a cooked STEERING
// lock expression every physics tick, reading the CURRENT values of
// the globals it references. The main loop therefore refreshes
// tSurfLockDir/tSurfLockUp every iteration while tSurfTrack is TRUE
// (SURFPROGRADE/SURFRETROGRADE active) so the lock follows the turning
// velocity vector. Without the refresh the lock would hold the
// direction snapshotted at keypress — the "not persistent" bug.
SET tSurfTrack TO FALSE.
SET tSurfSign TO 1.
SET tSurfLockDir TO V(0,1,0).
SET tSurfLockUp TO V(0,0,1).

// --- helpers ---

FUNCTION jf {
    PARAMETER tVal, tDec.
    SET tM TO 10 ^ tDec.
    SET tRounded TO ROUND(tVal * tM) / tM.
    RETURN tRounded:TOSTRING.
}

FUNCTION jq {
    PARAMETER tStr.
    RETURN """" + tStr + """".
}

// --- command handling (PLAN.md 4.3 / 4.6) ---
// Order line format: <VERB> <cmdId> [args...], typed by the bridge.
// Every order gets ACK <cmdId> (or ACK <cmdId> DUP for deduped event
// re-deliveries, or NAK <cmdId> <reason> on errors).

FUNCTION dedupSeen {
    PARAMETER tId.
    RETURN tDedup:INDEXOF(tId) >= 0.
}

FUNCTION dedupAdd {
    PARAMETER tId.
    IF tDedup:LENGTH >= 32 {
        tDedup:REMOVE(0).
    }
    tDedup:ADD(tId).
}

FUNCTION handleGuide {
    PARAMETER tId, tToks.
    IF tToks:LENGTH < 3 {
        PRINT "NAK " + tId + " badargs".
        RETURN.
    }
    SET tTarget TO tToks[2]:TOUPPER.
    IF tTarget = "PROGRADE" {
        LOCK STEERING TO PROGRADE.
        SET tSurfTrack TO FALSE.
        SET tSteerMode TO "PROGRADE".
        PRINT "ACK " + tId.
    } ELSE IF tTarget = "RETROGRADE" {
        LOCK STEERING TO RETROGRADE.
        SET tSurfTrack TO FALSE.
        SET tSteerMode TO "RETROGRADE".
        PRINT "ACK " + tId.
    } ELSE IF tTarget = "SURFPROGRADE" {
        // Surface-frame prograde (KSP navball SURFACE mode). The lock
        // expression reads tSurfLockDir/tSurfLockUp, which the main
        // loop refreshes every iteration while tSurfTrack is TRUE
        // (kOS re-evaluates cooked locks each physics tick), so the
        // ship tracks the turning velocity vector instead of holding
        // the keypress snapshot. Roll reference: current ship up; if
        // near-parallel to the velocity, fall back to ship right.
        // Below 0.5 m/s prograde is undefined: hold the last
        // direction (at keypress at rest: the current attitude).
        SET tSurfSign TO 1.
        SET tSurfTrack TO TRUE.
        IF SHIP:VELOCITY:SURFACE:MAG >= 0.5 {
            SET tSurfLockDir TO SHIP:VELOCITY:SURFACE:NORMALIZED * tSurfSign.
        } ELSE {
            SET tSurfLockDir TO SHIP:FACING:VECTOR.
        }
        SET tSurfLockUp TO SHIP:FACING * V(0,1,0).
        IF ABS(VDOT(tSurfLockDir, tSurfLockUp)) > 0.99 {
            SET tSurfLockUp TO SHIP:FACING * V(1,0,0).
        }
        LOCK STEERING TO LOOKDIRUP(tSurfLockDir, tSurfLockUp).
        SET tSteerMode TO "PROGRADE".
        PRINT "ACK " + tId.
    } ELSE IF tTarget = "SURFRETROGRADE" {
        // Surface-frame retrograde — exact negation of surface
        // prograde. Same live-tracking scheme as SURFPROGRADE.
        SET tSurfSign TO -1.
        SET tSurfTrack TO TRUE.
        IF SHIP:VELOCITY:SURFACE:MAG >= 0.5 {
            SET tSurfLockDir TO SHIP:VELOCITY:SURFACE:NORMALIZED * tSurfSign.
        } ELSE {
            SET tSurfLockDir TO SHIP:FACING:VECTOR.
        }
        SET tSurfLockUp TO SHIP:FACING * V(0,1,0).
        IF ABS(VDOT(tSurfLockDir, tSurfLockUp)) > 0.99 {
            SET tSurfLockUp TO SHIP:FACING * V(1,0,0).
        }
        LOCK STEERING TO LOOKDIRUP(tSurfLockDir, tSurfLockUp).
        SET tSteerMode TO "RETROGRADE".
        PRINT "ACK " + tId.
    } ELSE IF tTarget = "UP" {
        LOCK STEERING TO UP.
        SET tSurfTrack TO FALSE.
        SET tSteerMode TO "UP".
        PRINT "ACK " + tId.
    } ELSE IF tTarget = "KILL" {
        // Release the steering lock entirely — back to manual
        // control / SAS. Mode returns to NONE (no lock active).
        UNLOCK STEERING.
        SET tSurfTrack TO FALSE.
        SET tSteerMode TO "NONE".
        PRINT "ACK " + tId.
    } ELSE IF tTarget = "HEADING" {
        IF tToks:LENGTH < 5 {
            PRINT "NAK " + tId + " badargs".
            RETURN.
        }
        SET tH TO tToks[3]:TONUMBER(-999).
        SET tP TO tToks[4]:TONUMBER(-999).
        IF tH = -999 OR tP = -999 {
            PRINT "NAK " + tId + " badnums".
            RETURN.
        }
        // Optional 6th token: roll about the longitudinal axis.
        SET tR TO 0.
        IF tToks:LENGTH >= 6 {
            SET tR TO tToks[5]:TONUMBER(-999).
            IF tR = -999 {
                PRINT "NAK " + tId + " badnums".
                RETURN.
            }
        }
        // Pitch is UNCLAMPED (full range) per user request 2026-12-20 —
        // authorized deviation from PLAN 4.3's [-10, 90] clamp; kOS
        // HEADING() accepts any pitch angle. Heading [0, 360] and roll
        // [-180, 180] clamps retained (they match the UI dial ranges).
        IF tH < 0 { SET tH TO 0. }
        IF tH > 360 { SET tH TO 360. }
        IF tR > 180 { SET tR TO 180. }
        IF tR < -180 { SET tR TO -180. }
        LOCK STEERING TO HEADING(tH, tP, tR).
        SET tSurfTrack TO FALSE.
        SET tSteerMode TO "HEADING".
        SET tCmdH TO tH.
        SET tCmdP TO tP.
        SET tCmdR TO tR.
        PRINT "ACK " + tId.
    } ELSE {
        PRINT "NAK " + tId + " badtarget".
    }
}

FUNCTION handleThrottle {
    PARAMETER tId, tToks.
    IF tToks:LENGTH < 3 {
        PRINT "NAK " + tId + " badargs".
        RETURN.
    }
    SET tV TO tToks[2]:TONUMBER(-999).
    IF tV = -999 {
        PRINT "NAK " + tId + " badnum".
        RETURN.
    }
    IF tV > 1 { SET tV TO 1. }
    IF tV < 0 { SET tV TO 0. }
    LOCK THROTTLE TO tV.
    PRINT "ACK " + tId.
}

FUNCTION handleLine {
    PARAMETER tL.
    IF tL:LENGTH = 0 { RETURN. }
    SET tTokens TO tL:SPLIT(" ").
    IF tTokens:LENGTH < 2 {
        PRINT "NAK ? badline".
        RETURN.
    }
    SET tVerb TO tTokens[0]:TOUPPER.
    SET tCmdId TO tTokens[1].
    IF tCmdId:LENGTH = 0 {
        PRINT "NAK ? badline".
        RETURN.
    }

    IF tVerb = "STAGE" {
        // Event verb: dedup by cmdId (a duplicate would stage twice).
        IF dedupSeen(tCmdId) {
            PRINT "ACK " + tCmdId + " DUP".
        } ELSE {
            dedupAdd(tCmdId).
            STAGE.
            PRINT "ACK " + tCmdId.
        }
    } ELSE IF tVerb = "ABORT" {
        // Event verb: dedup. Full panic button: trigger KSP's own
        // abort action group (the Abort button / Backspace key),
        // move the throttle lever to 0 (persists after power-off),
        // ACK, then power the computer off from the main loop.
        // All steering/throttle locks die with the program.
        IF dedupSeen(tCmdId) {
            PRINT "ACK " + tCmdId + " DUP".
        } ELSE {
            dedupAdd(tCmdId).
            ABORT ON.
            SET SHIP:CONTROL:PILOTMAINTHROTTLE TO 0.
            PRINT "ACK " + tCmdId.
            SET tShutdownPending TO TRUE.
        }
    } ELSE IF tVerb = "GUIDE" {
        // State verb: naturally idempotent, no dedup needed.
        handleGuide(tCmdId, tTokens).
    } ELSE IF tVerb = "THROTTLE" {
        // State verb: naturally idempotent, no dedup needed.
        handleThrottle(tCmdId, tTokens).
    } ELSE {
        PRINT "NAK " + tCmdId + " badverb".
    }
}

// --- telemetry ---

FUNCTION printTelemetry {
    SET tUt TO TIME:SECONDS.
    SET tMet TO TIME:SECONDS - tMissionStart.

    SET tAltAsl TO SHIP:ALTITUDE.
    SET tAltAgl TO ALT:RADAR.

    SET tVelOrbit TO SHIP:VELOCITY:ORBIT:MAG.
    SET tVelSurface TO SHIP:VELOCITY:SURFACE:MAG.
    SET tVelVert TO SHIP:VERTICALSPEED.

    SET tApo TO -1.
    SET tPeri TO -1.
    SET tIncl TO -1.
    SET tEcc TO -1.
    SET tTA TO -1.
    IF SHIP:HASORBIT {
        SET tApo TO SHIP:ORBIT:APOAPSIS.
        SET tPeri TO SHIP:ORBIT:PERIAPSIS.
        SET tIncl TO SHIP:ORBIT:INCLINATION.
        SET tEcc TO SHIP:ORBIT:ECCENTRICITY.
        SET tTA TO SHIP:ORBIT:TRUEANOMALY.
    }

    SET tLat TO SHIP:LATITUDE.
    SET tLon TO SHIP:LONGITUDE.

    SET tThr TO THROTTLE.
    SET tStageNum TO STAGE:NUMBER.
    SET tStatus TO SHIP:STATUS.
    SET tShipMass TO SHIP:MASS.
    SET tThrustKN TO SHIP:THRUST.
    SET tDynPress TO SHIP:Q.

    SET tDvTotal TO SHIP:DELTAV:CURRENT.
    SET tDvStage TO STAGE:DELTAV:CURRENT.
    SET tDvTotalVac TO SHIP:DELTAV:VACUUM.

    SET tFuel TO 0.
    SET tFuelMax TO 0.
    SET tOxidizer TO 0.
    SET tOxidizerMax TO 0.
    SET tSolidFuel TO 0.
    SET tSolidFuelMax TO 0.
    SET tResLex TO STAGE:RESOURCESLEX.
    IF tResLex:HASKEY("LiquidFuel") {
        SET tFuel TO tResLex["LiquidFuel"]:AMOUNT.
        SET tFuelMax TO tResLex["LiquidFuel"]:CAPACITY.
    }
    IF tResLex:HASKEY("Oxidizer") {
        SET tOxidizer TO tResLex["Oxidizer"]:AMOUNT.
        SET tOxidizerMax TO tResLex["Oxidizer"]:CAPACITY.
    }
    IF tResLex:HASKEY("SolidFuel") {
        SET tSolidFuel TO tResLex["SolidFuel"]:AMOUNT.
        SET tSolidFuelMax TO tResLex["SolidFuel"]:CAPACITY.
    }

    // G-force from thrust/mass (no accelerometer sensor needed).
    // thrustKN is kN, mass is metric tons: a = thrustKN/massT m/s^2.
    // This is thrust-only G, not total felt G (which needs an ACC sensor).
    IF tShipMass > 0 {
        SET tGForce TO tThrustKN / (tShipMass * 9.81).
    } ELSE {
        SET tGForce TO 0.
    }
    SET tHasAtm TO SHIP:BODY:ATM:EXISTS.

    // --- attitude (for navball / artificial horizon) ---
    // Pitch: degrees above (+) or below (-) local horizontal.
    // Heading: compass degrees (0=N, 90=E, 180=S, 270=W).
    // Roll: bank angle in degrees, positive = right wing down.
    SET tFacingVec TO SHIP:FACING:VECTOR.
    SET tUpVec TO UP:VECTOR.
    SET tNorthVec TO NORTH:VECTOR.

    SET tPitch TO 90 - VANG(tFacingVec, tUpVec).

    // East = North x Up (left-handed KSP coords, sign checked via VDOT below).
    SET tEastVec TO VCRS(tNorthVec, tUpVec).
    SET tHoriz TO VXCL(tUpVec, tFacingVec).
    SET tHead TO 0.
    IF tHoriz:MAG > 0.01 {
        SET tHead TO VANG(tNorthVec, tHoriz).
        IF VDOT(tHoriz, tEastVec) < 0 {
            SET tHead TO 360 - tHead.
        }
    }

    // Roll: angle between ship's up and local up, measured around facing axis.
    // SHIP:FACING * V(0,1,0) rotates ship-frame Y (up) into world frame.
    SET tShipUp TO SHIP:FACING * V(0,1,0).
    SET tShipUpPerp TO VXCL(tFacingVec, tShipUp).
    SET tLocalUpPerp TO VXCL(tFacingVec, tUpVec).
    SET tRoll TO 0.
    IF tShipUpPerp:MAG > 0.01 AND tLocalUpPerp:MAG > 0.01 {
        SET tRoll TO VANG(tLocalUpPerp, tShipUpPerp).
        SET tRollCross TO VCRS(tLocalUpPerp, tShipUpPerp).
        IF VDOT(tRollCross, tFacingVec) < 0 {
            SET tRoll TO -tRoll.
        }
    }

    // --- prograde direction in ship frame (for navball markers) ---
    // Components: x = right, y = up, z = forward (nose).
    // Retrograde is the exact negation — computed dashboard-side.
    // Axis convention (x=right, y=up, z=forward) to be confirmed
    // visually against the stock navball in flight.
    SET tShipRight TO SHIP:FACING * V(1,0,0).
    SET tProgVec TO PROGRADE:VECTOR.
    SET tProgX TO VDOT(tProgVec, tShipRight).
    SET tProgY TO VDOT(tProgVec, tShipUp).
    SET tProgZ TO VDOT(tProgVec, tFacingVec).

    // Surface-frame prograde (KSP navball SURFACE mode). PROGRADE above
    // is orbital-frame only; KSP lets the pilot switch frames, and the
    // two genuinely disagree (on the pad, orbital velocity is ~175 m/s
    // of planetary rotation while surface velocity is ~0).
    // Zero vector on the pad — the dashboard hides the markers then.
    SET tSurfVec TO SHIP:VELOCITY:SURFACE.
    SET tSurfX TO 0.
    SET tSurfY TO 0.
    SET tSurfZ TO 0.
    IF tSurfVec:MAG > 0.01 {
        SET tSurfVec TO tSurfVec:NORMALIZED.
        SET tSurfX TO VDOT(tSurfVec, tShipRight).
        SET tSurfY TO VDOT(tSurfVec, tShipUp).
        SET tSurfZ TO VDOT(tSurfVec, tFacingVec).
    }

    // --- navball frame vectors for the dashboard's orthographic
    // projection. Emitting the actual axes (instead of making the UI
    // rebuild them from heading/pitch/roll) guarantees the ball
    // interior uses the exact same frame as the P/R markers.
    // axes: ship right / up / forward in world frame.
    // ref: horizontal north / horizontal east / local up in world frame.
    SET tNavUp TO UP:VECTOR:NORMALIZED.
    SET tNavN TO VXCL(tNavUp, NORTH:VECTOR).
    // kOS v1.6.0.1 has no EAST builtin (runtime error "Undefined
    // Variable Name 'east'") — HEADING(90,0) is due east and horizontal
    // by construction (KSP compass: 0=N, 90=E, 180=S, 270=W).
    SET tNavEDir TO HEADING(90, 0).
    SET tNavE TO VXCL(tNavUp, tNavEDir:VECTOR).
    IF tNavN:MAG > 0.01 {
        SET tNavN TO tNavN:NORMALIZED.
    } ELSE {
        SET tNavN TO tNavE:NORMALIZED.
    }
    IF tNavE:MAG > 0.01 {
        SET tNavE TO tNavE:NORMALIZED.
    } ELSE {
        SET tNavE TO tNavN:NORMALIZED.
    }

    SET tJson TO "{".
    SET tJson TO tJson + jq("ut") + ":" + jf(tUt, 1) + ",".
    SET tJson TO tJson + jq("boot") + ":" + jf(tMissionStart, 0) + ",".
    SET tJson TO tJson + jq("met") + ":" + jf(tMet, 1) + ",".
    SET tJson TO tJson + jq("alt_asl") + ":" + jf(tAltAsl, 1) + ",".
    SET tJson TO tJson + jq("alt_agl") + ":" + jf(tAltAgl, 1) + ",".
    SET tJson TO tJson + jq("vel_orbit") + ":" + jf(tVelOrbit, 1) + ",".
    SET tJson TO tJson + jq("vel_surface") + ":" + jf(tVelSurface, 1) + ",".
    SET tJson TO tJson + jq("vel_vert") + ":" + jf(tVelVert, 1) + ",".
    SET tJson TO tJson + jq("apo") + ":" + jf(tApo, 0) + ",".
    SET tJson TO tJson + jq("peri") + ":" + jf(tPeri, 0) + ",".
    SET tJson TO tJson + jq("incl") + ":" + jf(tIncl, 2) + ",".
    SET tJson TO tJson + jq("ecc") + ":" + jf(tEcc, 4) + ",".
    SET tJson TO tJson + jq("lat") + ":" + jf(tLat, 4) + ",".
    SET tJson TO tJson + jq("lon") + ":" + jf(tLon, 4) + ",".
    SET tJson TO tJson + jq("throttle") + ":" + jf(tThr, 2) + ",".
    SET tJson TO tJson + jq("stage") + ":" + jf(tStageNum, 0) + ",".
    SET tJson TO tJson + jq("status") + ":" + jq(tStatus) + ",".
    SET tJson TO tJson + jq("mass") + ":" + jf(tShipMass, 2) + ",".
    SET tJson TO tJson + jq("thrust") + ":" + jf(tThrustKN, 1) + ",".
    SET tJson TO tJson + jq("q") + ":" + jf(tDynPress, 4) + ",".
    SET tJson TO tJson + jq("dv_total") + ":" + jf(tDvTotal, 0) + ",".
    SET tJson TO tJson + jq("dv_stage") + ":" + jf(tDvStage, 0) + ",".
    SET tJson TO tJson + jq("dv_total_vac") + ":" + jf(tDvTotalVac, 0) + ",".
    SET tJson TO tJson + jq("fuel") + ":" + jf(tFuel, 1) + ",".
    SET tJson TO tJson + jq("fuel_max") + ":" + jf(tFuelMax, 1) + ",".
    SET tJson TO tJson + jq("oxidizer") + ":" + jf(tOxidizer, 1) + ",".
    SET tJson TO tJson + jq("oxidizer_max") + ":" + jf(tOxidizerMax, 1) + ",".
    SET tJson TO tJson + jq("solid_fuel") + ":" + jf(tSolidFuel, 1) + ",".
    SET tJson TO tJson + jq("solid_fuel_max") + ":" + jf(tSolidFuelMax, 1) + ",".
    SET tJson TO tJson + jq("g_force") + ":" + jf(tGForce, 2) + ",".
    SET tJson TO tJson + jq("pitch") + ":" + jf(tPitch, 1) + ",".
    SET tJson TO tJson + jq("heading") + ":" + jf(tHead, 1) + ",".
    SET tJson TO tJson + jq("roll") + ":" + jf(tRoll, 1) + ",".
    SET tJson TO tJson + jq("steering") + ":" + jq(tSteerMode) + ",".
    SET tJson TO tJson + jq("cmd_h") + ":" + jf(tCmdH, 1) + ",".
    SET tJson TO tJson + jq("cmd_p") + ":" + jf(tCmdP, 1) + ",".
    SET tJson TO tJson + jq("cmd_r") + ":" + jf(tCmdR, 1) + ",".
    SET tJson TO tJson + jq("ta") + ":" + jf(tTA, 1) + ",".
    SET tJson TO tJson + jq("prog_x") + ":" + jf(tProgX, 3) + ",".
    SET tJson TO tJson + jq("prog_y") + ":" + jf(tProgY, 3) + ",".
    SET tJson TO tJson + jq("prog_z") + ":" + jf(tProgZ, 3) + ",".
    SET tJson TO tJson + jq("surf_x") + ":" + jf(tSurfX, 3) + ",".
    SET tJson TO tJson + jq("surf_y") + ":" + jf(tSurfY, 3) + ",".
    SET tJson TO tJson + jq("surf_z") + ":" + jf(tSurfZ, 3) + ",".
    // Navball frame vectors (see above): axes = ship right/up/forward,
    // ref = horizontal north/east/local up, all in world frame.
    SET tJson TO tJson + jq("axes") + ":[".
    SET tJson TO tJson + "[" + jf(tShipRight:X, 3) + "," + jf(tShipRight:Y, 3) + "," + jf(tShipRight:Z, 3) + "],".
    SET tJson TO tJson + "[" + jf(tShipUp:X, 3) + "," + jf(tShipUp:Y, 3) + "," + jf(tShipUp:Z, 3) + "],".
    SET tJson TO tJson + "[" + jf(tFacingVec:X, 3) + "," + jf(tFacingVec:Y, 3) + "," + jf(tFacingVec:Z, 3) + "]".
    SET tJson TO tJson + "],".
    SET tJson TO tJson + jq("ref") + ":[".
    SET tJson TO tJson + "[" + jf(tNavN:X, 3) + "," + jf(tNavN:Y, 3) + "," + jf(tNavN:Z, 3) + "],".
    SET tJson TO tJson + "[" + jf(tNavE:X, 3) + "," + jf(tNavE:Y, 3) + "," + jf(tNavE:Z, 3) + "],".
    SET tJson TO tJson + "[" + jf(tNavUp:X, 3) + "," + jf(tNavUp:Y, 3) + "," + jf(tNavUp:Z, 3) + "]".
    SET tJson TO tJson + "],".
    SET tJson TO tJson + jq("has_atm") + ":" + jq(tHasAtm:TOSTRING).
    SET tJson TO tJson + "}".

    PRINT "<<< " + tJson + " >>>".
}

// --- main loop ---

CLEARSCREEN.
PRINT "KMC executor v0.9.0 — telemetry + commands".
PRINT "Telemetry every " + tTelemPeriod + "s; orders via terminal input.".
PRINT "".

// Flush any stale typed characters (e.g. the "run executor." line).
TERMINAL:INPUT:CLEAR().

UNTIL FALSE {
    // --- command input: drain ALL buffered chars each frame ---
    // kOS buffers input (PLAN fact F6), so nothing is lost while
    // telemetry prints. Draining the whole buffer each frame (instead
    // of one char per frame) shortens the command round-trip; the
    // bridge types at ~10 ms/char so only a few chars arrive per frame
    // in practice (a pasted burst may exceed one frame's IPU budget —
    // kOS then yields softly and the drain continues next frame).
    UNTIL NOT TERMINAL:INPUT:HASCHAR {
        SET tCh TO TERMINAL:INPUT:GETCHAR().
        IF tCh = TERMINAL:INPUT:ENTER {
            handleLine(tLine).
            SET tLine TO "".
            IF tShutdownPending {
                // Give the ACK a moment to reach the telnet stream,
                // then power the computer off (all locks die with it).
                WAIT 1.
                SHUTDOWN.
            }
        } ELSE IF tCh = TERMINAL:INPUT:BACKSPACE {
            IF tLine:LENGTH > 0 {
                SET tLine TO tLine:SUBSTRING(0, tLine:LENGTH - 1).
            }
        } ELSE {
            SET tLine TO tLine + tCh.
            IF tLine:LENGTH > 128 {
                SET tLine TO "".
            }
        }
    }

    // --- telemetry (0.2 s gate; effective rate is VM-bound) ---
    IF TIME:SECONDS - tLastTelem >= tTelemPeriod {
        SET tLastTelem TO TIME:SECONDS.
        printTelemetry().
    }

    // --- surface-frame steering tracking (every iteration) ---
    // kOS re-evaluates the STEERING lock expression every physics
    // tick, reading the CURRENT tSurfLockDir/tSurfLockUp globals.
    // Refresh them here so a SURFPROGRADE/SURFRETROGRADE lock follows
    // the turning velocity vector instead of holding the direction
    // snapshotted at keypress. Below 0.5 m/s the prograde direction
    // is undefined — keep the last snapshot (attitude hold).
    IF tSurfTrack {
        IF SHIP:VELOCITY:SURFACE:MAG >= 0.5 {
            SET tSurfLockDir TO SHIP:VELOCITY:SURFACE:NORMALIZED * tSurfSign.
            SET tSurfLockUp TO SHIP:FACING * V(0,1,0).
            IF ABS(VDOT(tSurfLockDir, tSurfLockUp)) > 0.99 {
                SET tSurfLockUp TO SHIP:FACING * V(1,0,0).
            }
        }
    }
    WAIT 0.
}
