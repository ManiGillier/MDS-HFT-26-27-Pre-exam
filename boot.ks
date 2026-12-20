// boot.ks — KMC auto-start boot script
// Kerbal Space Program 1 + kOS
//
// Set as the boot file via: SET CORE:BOOTFILENAME TO "boot.ks".
// Runs automatically when the kOS CPU boots, the scene reloads,
// or REBOOT. is issued.
//
// This script must exist on the LOCAL VOLUME (1:/), not the archive.

// Wait for the vessel to finish unpacking (physics fully loaded).
// Without this, ship systems may not respond during the first seconds
// after scene load.
WAIT UNTIL SHIP:UNPACKED.

// Ensure the executor is on the local volume (copy from archive).
// Harmless if already present — copypath overwrites.
copypath("0:/executor.ks", "1:/executor.ks").

// Start the telemetry executor.
run executor.
