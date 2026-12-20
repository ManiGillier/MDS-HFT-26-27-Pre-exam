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
// backslashes. The jq() helper wraps a string in literal double-quotes.

// --- configuration ---
SET telemPeriod TO 1.0.          // seconds between telemetry samples

// --- state ---
SET lastTelem TO TIME:SECONDS - telemPeriod.  // force immediate first sample
SET missionStart TO TIME:SECONDS.

// --- helpers ---

// Format a scalar for JSON with fixed decimal places.
FUNCTION jf {
    PARAMETER val, dec.
    SET m TO 10 ^ dec.
    SET rounded TO ROUND(val * m) / m.
    RETURN rounded:TOSTRING.
}

// Wrap a string in literal double-quotes for JSON.
// Kerboscript escapes " by doubling it inside strings.
// Named "jq" because "q" is a builtin kOS function and can't be shadowed.
FUNCTION jq {
    PARAMETER s.
    RETURN """" + s + """".
}

// --- telemetry ---

FUNCTION printTelemetry {
    // Time
    SET ut TO TIME:SECONDS.
    SET met TO TIME:SECONDS - missionStart.

    // Altitude
    SET altAsl TO SHIP:ALTITUDE.
    SET altAgl TO ALT:RADAR.

    // Velocity
    SET velOrbit TO SHIP:VELOCITY:ORBIT:MAG.
    SET velSurface TO SHIP:VELOCITY:SURFACE:MAG.
    SET velVert TO SHIP:VERTICALSPEED.

    // Orbit (may not exist when sub-orbital or landed)
    SET apo TO -1.
    SET peri TO -1.
    SET incl TO -1.
    SET ecc TO -1.
    IF SHIP:HASORBIT {
        SET apo TO SHIP:ORBIT:APOAPSIS.
        SET peri TO SHIP:ORBIT:PERIAPSIS.
        SET incl TO SHIP:ORBIT:INCLINATION.
        SET ecc TO SHIP:ORBIT:ECCENTRICITY.
    }

    // Position
    SET lat TO SHIP:LATITUDE.
    SET lon TO SHIP:LONGITUDE.

    // Vessel state
    SET thr TO THROTTLE.
    SET stageNum TO STAGE:NUMBER.
    SET status TO SHIP:STATUS.
    SET shipMass TO SHIP:MASS.
    SET thrustKN TO SHIP:THRUST.
    SET dynPress TO SHIP:Q.

    // Delta-V (native kOS stock calculation)
    SET dvTotal TO SHIP:DELTAV:CURRENT.
    SET dvStage TO STAGE:DELTAV:CURRENT.
    SET dvTotalVac TO SHIP:DELTAV:VACUUM.

    // Stage resources
    SET fuel TO 0.
    SET fuelMax TO 0.
    SET oxidizer TO 0.
    SET oxidizerMax TO 0.
    SET solidFuel TO 0.
    SET solidFuelMax TO 0.
    SET resLex TO STAGE:RESOURCESLEX.
    IF resLex:HASKEY("LiquidFuel") {
        SET fuel TO resLex["LiquidFuel"]:AMOUNT.
        SET fuelMax TO resLex["LiquidFuel"]:CAPACITY.
    }
    IF resLex:HASKEY("Oxidizer") {
        SET oxidizer TO resLex["Oxidizer"]:AMOUNT.
        SET oxidizerMax TO resLex["Oxidizer"]:CAPACITY.
    }
    IF resLex:HASKEY("SolidFuel") {
        SET solidFuel TO resLex["SolidFuel"]:AMOUNT.
        SET solidFuelMax TO resLex["SolidFuel"]:CAPACITY.
    }

    // Sensors
    SET accMag TO SHIP:SENSORS:ACC:MAG.
    SET gForce TO accMag / 9.81.
    SET hasAtm TO SHIP:BODY:ATM:EXISTS.

    // Build JSON line. jq("key") produces "key" with literal quotes.
    SET json TO "{".
    SET json TO json + jq("ut") + ":" + jf(ut, 1) + ",".
    SET json TO json + jq("met") + ":" + jf(met, 1) + ",".
    SET json TO json + jq("alt_asl") + ":" + jf(altAsl, 1) + ",".
    SET json TO json + jq("alt_agl") + ":" + jf(altAgl, 1) + ",".
    SET json TO json + jq("vel_orbit") + ":" + jf(velOrbit, 1) + ",".
    SET json TO json + jq("vel_surface") + ":" + jf(velSurface, 1) + ",".
    SET json TO json + jq("vel_vert") + ":" + jf(velVert, 1) + ",".
    SET json TO json + jq("apo") + ":" + jf(apo, 0) + ",".
    SET json TO json + jq("peri") + ":" + jf(peri, 0) + ",".
    SET json TO json + jq("incl") + ":" + jf(incl, 2) + ",".
    SET json TO json + jq("ecc") + ":" + jf(ecc, 4) + ",".
    SET json TO json + jq("lat") + ":" + jf(lat, 4) + ",".
    SET json TO json + jq("lon") + ":" + jf(lon, 4) + ",".
    SET json TO json + jq("throttle") + ":" + jf(thr, 2) + ",".
    SET json TO json + jq("stage") + ":" + jf(stageNum, 0) + ",".
    SET json TO json + jq("status") + ":" + jq(status) + ",".
    SET json TO json + jq("mass") + ":" + jf(shipMass, 2) + ",".
    SET json TO json + jq("thrust") + ":" + jf(thrustKN, 1) + ",".
    SET json TO json + jq("q") + ":" + jf(dynPress, 4) + ",".
    SET json TO json + jq("dv_total") + ":" + jf(dvTotal, 0) + ",".
    SET json TO json + jq("dv_stage") + ":" + jf(dvStage, 0) + ",".
    SET json TO json + jq("dv_total_vac") + ":" + jf(dvTotalVac, 0) + ",".
    SET json TO json + jq("fuel") + ":" + jf(fuel, 1) + ",".
    SET json TO json + jq("fuel_max") + ":" + jf(fuelMax, 1) + ",".
    SET json TO json + jq("oxidizer") + ":" + jf(oxidizer, 1) + ",".
    SET json TO json + jq("oxidizer_max") + ":" + jf(oxidizerMax, 1) + ",".
    SET json TO json + jq("solid_fuel") + ":" + jf(solidFuel, 1) + ",".
    SET json TO json + jq("solid_fuel_max") + ":" + jf(solidFuelMax, 1) + ",".
    SET json TO json + jq("g_force") + ":" + jf(gForce, 2) + ",".
    SET json TO json + jq("has_atm") + ":" + jq(hasAtm:TOSTRING).
    SET json TO json + "}".

    PRINT "<<< " + json + " >>>".
}

// --- main loop ---

CLEARSCREEN.
PRINT "KMC executor v0.1 — telemetry only".
PRINT "Printing telemetry every " + telemPeriod + "s.".
PRINT "".

UNTIL FALSE {
    IF TIME:SECONDS - lastTelem >= telemPeriod {
        SET lastTelem TO TIME:SECONDS.
        printTelemetry().
    }
    WAIT 0.  // yield to next physics tick
}
