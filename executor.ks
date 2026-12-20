// executor.ks — KMC telemetry producer
// Kerbal Space Program 1 + kOS
//
// Prints one telemetry line per second to the terminal, framed as:
//   <<< {json} >>>
//
// The bridge service parses these lines out of the telnet stream.
// This script is READ-ONLY: it never reads terminal input.
//
// Tested kOS version: TO-FILL-DURING-VALIDATION
// AI assistance: written by Mistral Vibe, validated in-game by human.
//
// NOTE: Kerboscript escapes quotes by DOUBLING them (""), not with
// backslashes. All variables use a "t" prefix to avoid clobbering
// kOS builtin readonly variables (status, alt, apo, peri, lat, lon,
// throttle, time, ship, stage, etc. are all reserved).

// --- configuration ---
SET tTelemPeriod TO 1.0.

// --- state ---
SET tLastTelem TO TIME:SECONDS - tTelemPeriod.
SET tMissionStart TO TIME:SECONDS.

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
    IF SHIP:HASORBIT {
        SET tApo TO SHIP:ORBIT:APOAPSIS.
        SET tPeri TO SHIP:ORBIT:PERIAPSIS.
        SET tIncl TO SHIP:ORBIT:INCLINATION.
        SET tEcc TO SHIP:ORBIT:ECCENTRICITY.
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
    SET tJson TO tJson + jq("has_atm") + ":" + jq(tHasAtm:TOSTRING).
    SET tJson TO tJson + "}".

    PRINT "<<< " + tJson + " >>>".
}

// --- main loop ---

CLEARSCREEN.
PRINT "KMC executor v0.1 — telemetry only".
PRINT "Printing telemetry every " + tTelemPeriod + "s.".
PRINT "".

UNTIL FALSE {
    IF TIME:SECONDS - tLastTelem >= tTelemPeriod {
        SET tLastTelem TO TIME:SECONDS.
        printTelemetry().
    }
    WAIT 0.
}
