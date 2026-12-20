# In-Game Validation — KMC Telemetry Milestone

**Date:** _to fill in_
**kOS version:** _to fill in_
**KSP version:** _to fill in_
**Validator:** _to fill in_

## Prerequisites

- [ ] KSP 1 installed with kOS mod
- [ ] Vessel with a kOS CPU (any probe core or the dedicated kOS CPU part)
- [ ] `executor.ks` copied to the vessel's kOS volume
- [ ] "Simulate in Background" = ON (main menu → General settings)
- [ ] Telnet server enabled (app launcher → Telnet button, or `SET CONFIG:TELNET TO TRUE.`)

## Setup

1. Copy `executor.ks` to your KSP installation's `Ships/Script/` folder
   (this is the shared archive volume accessible from all vessels).
2. Launch KSP, load your vessel.
3. Open the kOS terminal on the vessel's CPU.
4. If the script is in the archive: `COPY executor FROM archive.` then `RUN executor.`
   Or if already on the volume: `RUN executor.`
5. Enable telnet: click the Telnet button on the kOS app launcher panel.

## Validation Steps

### Step 1: Telnet connectivity

```bash
python scripts/telnet-probe.py --host 127.0.0.1 --port 5410
```

- [ ] Connection succeeds (no "FAILED to connect")
- [ ] Attach menu appears listing the vessel's CPU
- [ ] CPU selection works (type the number, press Enter)

**Notes:** _

### Step 2: Executor starts

- [ ] After attaching, `run executor.` is accepted
- [ ] "KMC executor v0.1 — telemetry only" appears in the terminal
- [ ] No script errors (red text in kOS terminal)

**Notes:** _

### Step 3: Telemetry frames arrive

- [ ] `<<< {json} >>>` lines appear at ~1 Hz
- [ ] Probe shows `[TELEM #N]` lines with parsed values
- [ ] No `[GARBLED]` lines

**Notes:** _

### Step 4: Field-by-field verification

Check each field in the telemetry JSON against the kOS terminal:

| Field | kOS suffix used | Expected | Actual | OK? |
|---|---|---|---|---|
| `ut` | `TIME:SECONDS` | universal time | | [ ] |
| `met` | `TIME:SECONDS - missionStart` | seconds since script start | | [ ] |
| `alt_asl` | `SHIP:ALTITUDE` | matches altimeter | | [ ] |
| `alt_agl` | `ALT:RADAR` | matches radar altimeter | | [ ] |
| `vel_orbit` | `SHIP:VELOCITY:ORBIT:MAG` | matches orbital velocity | | [ ] |
| `vel_surface` | `SHIP:VELOCITY:SURFACE:MAG` | matches surface velocity | | [ ] |
| `vel_vert` | `SHIP:VERTICALSPEED` | matches vertical speed | | [ ] |
| `apo` | `SHIP:ORBIT:APOAPSIS` | matches orbit display | | [ ] |
| `peri` | `SHIP:ORBIT:PERIAPSIS` | matches orbit display | | [ ] |
| `incl` | `SHIP:ORBIT:INCLINATION` | matches orbit display | | [ ] |
| `ecc` | `SHIP:ORBIT:ECCENTRICITY` | matches orbit display | | [ ] |
| `lat` | `SHIP:LATITUDE` | matches lat display | | [ ] |
| `lon` | `SHIP:LONGITUDE` | matches lon display | | [ ] |
| `throttle` | `THROTTLE` | 0..1 | | [ ] |
| `stage` | `STAGE:NUMBER` | matches stage display | | [ ] |
| `status` | `SHIP:STATUS` | LANDED/FLYING/ORBITING/etc | | [ ] |
| `mass` | `SHIP:MASS` | metric tons | | [ ] |
| `thrust` | `SHIP:THRUST` | kN | | [ ] |
| `q` | `SHIP:Q` | dynamic pressure | | [ ] |
| `dv_total` | `SHIP:DELTAV:CURRENT` | matches stage dV display | | [ ] |
| `dv_stage` | `STAGE:DELTAV:CURRENT` | matches current stage dV | | [ ] |
| `dv_total_vac` | `SHIP:DELTAV:VACUUM` | vacuum dV | | [ ] |
| `fuel` | `STAGE:RESOURCESLEX["LiquidFuel"]:AMOUNT` | matches fuel gauge | | [ ] |
| `fuel_max` | `STAGE:RESOURCESLEX["LiquidFuel"]:CAPACITY` | | | [ ] |
| `oxidizer` | `STAGE:RESOURCESLEX["Oxidizer"]:AMOUNT` | | | [ ] |
| `solid_fuel` | `STAGE:RESOURCESLEX["SolidFuel"]:AMOUNT` | | | [ ] |
| `g_force` | `SHIP:SENSORS:ACC:MAG / 9.81` | ~1 on pad, higher under thrust | | [ ] |
| `has_atm` | `SHIP:BODY:ATM:EXISTS` | True on Kerbin | | [ ] |

### Step 5: Edge cases

- [ ] **Landed/prelaunch:** `apo` and `peri` should be -1 (no orbit)
- [ ] **Sub-orbital flight:** `apo`/`peri` may be negative or missing
- [ ] **In orbit:** `apo`/`peri`/`incl`/`ecc` all populated
- [ ] **Stage with no liquid fuel** (e.g., solid-only): `fuel`=0, no crash
- [ ] **Stage with solid fuel:** `solid_fuel` populated

### Step 6: Full stack test (Docker)

```bash
docker compose up --build
```

- [ ] All 4 containers start (db, core-api, bridge, web)
- [ ] Bridge connects to game via `host.docker.internal:5410`
- [ ] Telemetry flows: game → bridge → core-api → Postgres
- [ ] Dashboard at http://localhost:8080 shows live data
- [ ] WebSocket connection establishes (status shows "Live")
- [ ] Trajectory plots render
- [ ] Orbit diagram renders (when in orbit)

## Results Summary

**Overall:** [ ] PASS / [ ] PARTIAL / [ ] FAIL

**Fields that failed or need fixing:**
_

**Garbled line rate:** _ (target: <5%)

**Maximum reliable line length observed:** _ characters

**IPU usage:** [ ] Default (200) is fine / [ ] Raised to: _

**Notes for executor.ks fixes:**
_
