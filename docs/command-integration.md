# Decapper command API schema 1

## Connection and execution
Python selects one TCP or UART route. Each route has its own state, response queue,
timeout and position cache. Connecting sends VERSION, GSTA, SPEED, then PCONFIG.
PCONFIG replies with `1,<Decapper PL base index>`; software uses that base rather
than assuming index 35. An unsupported reply or capability timeout falls back to
legacy queries. Extended teaching, parameter editing and finite LR require schema 1.

CR and LF are checked initially. Each selected terminator is appended to every
command, including handshake and queries. TCP and RS232C commands require CRLF.
TCP/RS232C frames accept at most 253 command bytes plus CRLF; longer frames are
discarded without executing a truncated prefix. USB CLI reserves terminator space
in its existing 50-byte buffer (47 command bytes); either Enter form becomes CRLF.

A motion response acknowledges registration, not mechanical completion. GSTATE
operation/result correlates acceptance and completion. Three-second response timeouts
never resend motion. STOP preempts a pending request. State older than three seconds,
unknown outcomes, Busy and faults block new motion. There is no automatic fault clear,
SAVE, reconnect replay, or transport fallback.

Legacy GSTA has no operation identity. A fast motion may finish between samples;
when completion cannot be established, the UI explicitly asks for STOP then a fresh
state query. It never silently assumes completion or retries the motion. Updating
firmware to schema 1 enables normal completion correlation.

## Commands
All replies start with the received command name and end in CRLF.
Failures use INVALID, UNSUPPORTED, RANGE, BUSY, NO_RPOS, FAIL or an E#### code.

| Request | Reply body / behavior |
|---|---|
| PCONFIG | 1,base |
| GPOS Z / GPOS R | axis,value (Z mm, R turns, since 2026-11-26); pure read, never changes the legacy teaching candidate |
| RPOS | Z,R current snapshots (Z mm, R turns; the captured candidates stay in pulses); captures both pending targets without changing PL |
| RPOS Z / RPOS R | single-axis snapshot (Z mm / R turns); captures only the requested target |
| SAVE Z | Persist the captured Z position as ZCap_UpPos only |
| SAVE R | Persist the captured signed R position as RDecapPos only |
| SAVE Z,R | INVALID. Select one axis with SAVE Z or SAVE R |
| PGET index | index,value from current RAM; float values retain 32-bit precision. Offsets 0..22 (36..58 on the standard build); offset 22 is the CAP R current percent |
| TEACH index,value | OK after changing a whitelisted RAM target; validates idle state and limits. Z offsets 16..18 use mm (x800 pulse); index base+21 (RDecapPos) uses turns, see below |
| SAVE 1 / SAVE | OK / FAIL after backup/main EEPROM CRC and exact readback; ignores legacy RPOS candidate. Bare SAVE is identical to SAVE 1 (2026-12-01; earlier firmware replied INVALID) |
| LOAD | OK HOME_REQUIRED / FAIL; validated settings apply to RAM/drivers under maintenance lock |
| GSTA / ST | busy,enable,homed,error,error_code,isGripCap,isGripBody,isVialDetect. The first five fields are unchanged. 2026-12-03: field 7 changed meaning and field 8 was added (see below). |
| GSTATE | busy,homed,error,paused,phase,idle,error_code,operation_id,result |
| GERR / ERR | Current error code. A latched Decapper fault takes precedence |
| GERD / ERD | First Decapper fault detail with operation, step and condition. LR includes the CAP/DECAP half and completed count |
| CLR / CLEAR | Clear the fault once idle |
| GSENSOR | CT,ZHigh(Z+ lower, pin 1),ZLow(Z- upper/HOME, pin 2),YForward,YBack,CapOpen,CapClose,BodyOpen,BodyClose (display: limits 1 = reached, Open/Close/CT 1 = detected; raw pins via DI) |
| LR count | LR acknowledgement; count 1..1000000, completes after the final full CAP cycle. FAIL before HOME (homed=0); nothing is registered |
| GLR | completed_count,limit,cap_decap_phase,paused,busy |
| GDC / GDC 0 | miss_count,check_count,ignore_mode. Counts automatic DECAP/CAP starts (including each LR half) where CT was not detected; GDC 0 clears both counts first. RAM only, cleared at power-on. ignore_mode = current CTIGN value. The PC S/W Longrun tab polls it every 2 s (column "CT미감지") |
| CTIGN / CTIGN 0\|1 | LR CT ignore mode (2026-12-07), reply 0 or 1. Accepted while running and applied from the next LR half. Off at power-on. The PC S/W Longrun tab checkbox "CT 무시" keeps every connected module at the checked value |
| SL | STATE=<GSTATE fields>;SENSOR=<GSENSOR fields> |
| CD | TARGET_Z=value;TARGET_R=value;SPEED=value;LR=<GLR fields> |
| PL | All 22 Decapper index,value pairs (offsets 0..21) separated by semicolons; offset 22 (CAP R current %) is not in this list, read it with PGET |
| PL index,value | OK, then Python requests PGET index to read back RAM |

LR CT ignore mode (CTIGN, 2026-12-07; it replaces the 2026-12-04 build switch `CT_DETECT_IGNORE_TEST`): with CTIGN 1, an LR half whose CT input is still not detected after the CT_DETECT_WAIT_MS (3 s) wait runs as if CT were detected instead of stopping with E2820, and the miss is counted for GDC. With CTIGN 0 (power-on default) LR stops with E2820 as before. Standalone DECAP/CAP are never affected: without CT they end without motion. The Body grip check (E2880) still stops the sequence if no vial is actually there.

GSTATE result: 0 none, 1 accepted/running, 2 completed, 3 stopped, 4 fault.
Operation id is incremented at request registration. Phase numbers are the firmware
FSM enums, not percentages. Sensor bits are electrical observations, not inverted
logical ON values. GLR counts complete DECAP/CAP pairs. Limit 0 means legacy unlimited LR.
USB CLI keeps its detailed SL/CD/PL console output and also returns the summary.

## Decapper motion faults

| Code | Meaning |
|---|---|
| E2800 | Motor stop or arrival confirmation timed out. Z/R move windows are max(5 s, 2 x (distance/speed + speed/accel) + 1 s) at the scaled speed, so slower SPEED or longer travel does not trip it |
| E2810 | Z/R target or observed position is outside its limits, or the limit settings are invalid |
| E2820 | Decapper state fault. LR also stops with this code when the CT vial sensor stays off for CT_DETECT_WAIT_MS (3 s, 2026-11-20) at the start of a DECAP/CAP half (GERD: LR/DECAP step=0 ... - CT vial not detected) |
| E2850 | Z Home input did not activate during HOME search. The fast-search window covers Limit_PosZ at the HOME speed (1.25 x + 1 s, at least 5 s) |
| E2851 | Z Home input did not release during HOME backoff, or is still active at the HOME offset position (HOME step=17) |
| E2860 | Y Forward limit was not reached |
| E2861 | Y Back limit was not reached |
| E2870 | Cap release did not confirm Open=1 and Close=0 |
| E2871 | Cap gripper Open and Close both active (1/1) for 50 ms (idle or running): sensor fault, stops all motion; re-raised after CLR while still 1/1 |
| E2872 | DECAP/UDECAP Cap grip did not confirm Open=0 and Close=0 (cap held) within CAP_GRIP_WAIT_MS + 5 s (step 7). No rotation or lift happens. Usually the gripper closed empty (Close=1) (2026-12-01) |
| E2873 | After the DECAP rotation and Z return the Cap gripper is not holding the cap (not Open=0/Close=0): the cap did not unscrew (R stalled or the gripper slipped). DECAP/LR step 10 (before the Body is released), UDECAP step 12 (2026-12-01) |
| E2874 | CAP/UCAP/LR CAP half started without a cap in the Cap gripper (not Open=0/Close=0). Checked at step 0 before Y, Body, Z or R move (2026-12-01) |
| E2880 | Body hold did not confirm Open=0 and Close=0. Also raised at DECAP step 10 when the Body is no longer holding the vial after the Z return (vial pulled out with the cap, 2026-12-01) |
| E2881 | Body gripper Open and Close both active (1/1) for 50 ms (idle or running): sensor fault, stops all motion; re-raised after CLR while still 1/1 |
| E2882 | Body release did not confirm Open=1 and Close=0 within BODY_GRIP_WAIT_MS + 5 s (6 s) before a Y move (DECAP/CAP start and end, HOME, ORG). Y is not moved (2026-12-01; previously the wait passed on time alone) |
| E2890 | Homed Z move blocked or stopped by the active High = Z+ (lower, pin 1) input (either direction) |
| E2891 | Homed Z move blocked or stopped by the active Low = Z- (upper HOME switch, pin 2) input (either direction) |
| E2892 | Z High and Low inputs are both active during a homed Z move |

Z limit raw inputs are active-high (Z_LIMIT_ACTIVE_LEVEL=1); internally the logical value stays 0 = reached,
but GSENSOR and GERD show limits as 1 = reached (2026-11-20).
Z limits are checked only after HOME has completed (isHomed=1, 2026-11-19). Before that,
including the whole HOME sequence, limit inputs never fault and Z moves are not blocked.
Once homed, Z moves check the limits before launch and during travel, and a single active
switch faults regardless of travel direction; recover with CLR and then HOME. HOME
searches in the Z- direction (upward) for the Low = Z- input (2026-11-20 naming: High = Z+ = lower switch,
Low = Z- = upper HOME switch; standard Vial Decapper wiring: Low = pin 1, High = pin 0; STANOS: Low = pin 2, High = pin 1;
standard Vial inputs are the STANOS inputs moved down by one with CT detect moved from pin 0 to pin 8),
finds the Low (HOME) activation point with a slow re-approach, labels it -1000 pulses
(Z_HOME_OFFSET_PULSE, about 0.31 mm at 3200 pulse/mm), moves down (+) to Z=0 at the
slow HOME speed (HOME steps 16/17) and requires Low (HOME) to be released there
(otherwise E2851). Z=0 therefore sits below the switch and normal operation
never touches it: after HOME any Z move while the Low (upper HOME) input is
active faults with E2891, including the return to Z=0 (the former 800-pulse
home-zone exemption is removed). During HOME, the search steps use High as
their normal stop input; Low is not checked and only the step timeouts apply. A limit
fault stops Z/R and turns off both Y outputs. GERD includes the active input
levels and the operation phase.

For E2870, GERD can return LR/CAP step=9 completed=123 - Cap release not confirmed (Open=0 Close=0 expected 1/0).
GSENSOR reports logical sensor values, not raw pins (2026-11-19): each input is
compared with its active level in CDecap.h (Z_LIMIT_ACTIVE_LEVEL=1,
Y_LIMIT_ACTIVE_LEVEL=0, GRIP_SENSOR_ACTIVE_LEVEL=0, CT_DETECT_ACTIVE_LEVEL=1), so
limits are 0 = reached internally and Cap/Body Open/Close and CT are 1 = detected.
Since 2026-11-20 GSENSOR and the GERD sensor details invert the Z H/L and Y F/B
limits for display, so every GSENSOR field reads 1 = detected (e.g. Y at Forward
reports YForward=1,YBack=0; GERD prints H/L/F/B the same way). Use DI
for raw pins. The USB SL display includes the latched Z H/L, Y F/B,
Cap Open/Close and Body Open/Close combination diagnostics. Those flags are
diagnostic only. DECAP Cap engagement uses its existing minimum dwell. Check the first GSENSOR field for Vial detection at Y Forward.
After checking the cause, clear the fault with CLR before requesting motion again.

## Pneumatic commands and outputs

| Function | DO order | Command and output pattern |
|---|---|---|
| Y axis | DO 1, DO 2 | `READY 0` Forward = `10`, `READY 1` Back = `01`, Y stop = `00` |
| Cap gripper | DO 3, DO 4 | `CGRIP 1` grips with `10`, `CGRIP 0` releases with `01` |
| Body gripper | DO 7, DO 8 | `BGRIP 1` grips with `10`, `BGRIP 0` releases with `01` |

In each pair, `1` means the logical output is ON. The gripper `00` pattern
is reserved in the firmware output helper. The gripper commands use only
grip and release, and `STOP` preserves gripper outputs while turning off Y.
`DO` writes individual output channels directly and replies BUSY without touching
any output while the Decapper is not idle (running, paused LR or maintenance); it
stays available in a stopped fault state. Use the pneumatic commands
to control the paired outputs through their normal sequence.

## Decapper parameter offsets from advertised base

| Offset | Field / unit |
|---|---|
| 0,1 | Z/R running current (A, float) |
| 2,3 | Z/R maximum current code: 0=3.1 A range, 1=1.7 A range |
| 4,5 | Z/R hold current percentage, 0..100 |
| 6 | Resolution code 0..8: 51200,25600,12800,6400,3200,1600,800,400,200 pulses/revolution |
| 7,8 | Z basic position limit (mm) / R basic position limit (turns) |
| 9,10 | Z negative/positive software limits (mm) |
| 11,12 | R negative/positive software limits (turns) |
| 13 | Software limits enabled, 0/1 |
| 14,15 | Z acceleration (mm/s^2) / velocity (mm/s) |
| 16,17,18 | Z cap upper / side / origin position (mm) |
| 19,20 | R acceleration (turns/s^2) / velocity (turns/s) |
| 21 | R signed absolute DECAP target (turns, 0.1 step); CAP=0 |

TEACH permits offsets 16,17,18,21 only. The editor exposes the 22 actual Decapper
fields; unrelated legacy PL slots that do not change RAM are not offered.
Resolution and current-selection codes are checked in both UI and firmware.
Position preflight uses current RAM basic limits intersected with enabled software
limits. REL MOVE also requires a recently read position to calculate the endpoint;
firmware remains the final validator.

Z coordinate direction (2026-11-20): Z coordinates are positive downward, matching the
other projects and the IO list (Z- = upper HOME switch on pin 2, Z+ = lower switch on pin 1).
HOME searches toward Z-, Z=0 is Z_HOME_OFFSET_PULSE below the switch, and the cap upper/side
positions (offsets 16/17) and Z software limits are positive below Z=0 (factory defaults
12000/24000). GPOS Z, RPOS Z, MOVE A/R Z, TEACH and PL use this convention. The motor wiring
and physical motion are unchanged: TMC429 inv_dir is shared by all channels, so only the Z
coordinate sign is converted in firmware (Z_COORD_SIGN = -1 in CDecap.h). Values taught
before this change must be re-entered with the opposite sign.

CAP/DECAP Z+R synchronized move (2026-11-20): while Z travels between the cap upper
and side positions, R travels to RDecapPos (DECAP) or 0 (CAP), e.g. 4 turns =
4 x 230400 = 921600 pulse (one R output turn measured as 230400 pulse on 2026-11-20). For that one move the firmware keeps R acceleration (offset 19)
and derives Z velocity/acceleration so both axes finish together; R velocity is trimmed
down by up to one Z velocity step (about 122 pulse/s of Z) to absorb rounding. Z is never faster
than offsets 14/15 and R never faster than offset 20, so set the cycle time with offset 20.
Z approach/return and manual MOVE still use offsets 14/15 unchanged. TMC429 units
(16 MHz, PULSE_DIV=1, RAMP_DIV=6): velocity step 122 pulse/s, acceleration step
3725 pulse/s^2; AMAX below 9 (about 33,500 pulse/s^2) has no valid PMUL/PDIV pair,
so the synchronized Z acceleration is at least 9 steps. Keep SPEED 100 for the
finest timing; other SPEED values stay synchronized within about 0.3 %.

Applying a parameter changes RAM. EEPROM Save confirms saving the whole configuration.
Current/resolution changes may require SAVE 1 followed by LOAD or reboot and a new HOME.
LOAD reinitializes driver coordinates, so the previous home reference is invalid.
Plain RPOS captures the current Z and R coordinates and returns Z,R, including during motion. RPOS Z and
RPOS R still capture individual targets. SAVE Z and SAVE R persist the corresponding captured target. The settings UI uses GPOS for reads and SAVE 1 for an explicit whole-RAM save.

## Screen and verification
Test / Teaching / Debug / Status names are preserved. Status contains only SL/CD/PL.
Debug offers separate Longrun buttons: Unlimited Start sends plain LR and works
with legacy firmware; Count Start sends LR count and requires schema 1. STOP ends
either mode. Completed count is read from GLR on schema-1 firmware, increasing
once per finished DECAP/CAP pair; legacy firmware still counts internally but cannot
provide the new GLR display.
The upper Teaching & Motion panel uses a 60:40 starting ratio with Command,
subject to the page minimum sizes. Motion tabs have no scroll areas. State/F/W/API appear in a small
single line; full state is also available as a tooltip. Minimum window size is 1000x720.

Software tests run with:
`.venv/Scripts/python.exe -m unittest discover -s tests`.

Firmware host tests run with Python and a C compiler:
set ZIG_EXE to Zig 0.13.0, then run every `tests/safety/test_*.py`.
They exercise real parser/handlers/FSM with mocked hardware, including 1000 long-run
cycles, 28 pause/resume phase cases, serial framing and EEPROM failure paths.
STM32 ARM compile/link is separately checked. These are offline tests: mechanical
motion, live sensor polarity, real EEPROM persistence and flashing require equipment validation.


GSTA grip flags are 0/1. isGripCap uses both Cap sensors off. isGripBody (2026-12-03) uses both Body sensors off, the same rule as the cap. isVialDetect (field 8, 2026-12-03; field 7 isGripBody before) records the last CT detection at Y Forward. A reading at Back or between limits does not change the last Vial state. READY 0 is Forward and READY 1 is Back.

## R-axis teaching and absolute endpoints (2026-11-10)

- HOME re-runs the Z/Y homing sequence. It stops R and defines its stationary position as software R=0; it does not search for an R home sensor.
- HOME first releases the Cap gripper and waits 1.5 s (HOME_GRIP_RELEASE_WAIT_MS, HOME step 18) before Z moves (2026-11-20), so a cap still gripped after a power cycle is not lifted by Z. The wait is time-based only: no gripper sensor is checked and it has no fault code. Since 2026-11-25 HOME does not release the Body at the start: the Body keeps its current state (held stays held) until Z is zeroed, so a vial whose cap is pressed against the Z head is not lifted, and it is released only before Y moves (HOME steps 15 and 19).
- Move R with an absolute teaching move from zero. `RPOS R` captures that signed coordinate as a pending RDecapPos target. Negative coordinates remain negative.
- Plain `RPOS` captures both coordinates and replies Z,R. Use `SAVE Z` or `SAVE R` to write the selected target. `RPOS Z` / `RPOS R` capture only the requested target.
- `SAVE Z` and `SAVE R` validate and save only the selected target. A failed axis save leaves both RAM values and candidates available for retry.
- `SAVE 1` ignores pending snapshots and saves current RAM, preserving the existing explicit API contract. A successful axis save consumes its own candidate. Successful SAVE 1, explicit TEACH/PL, LOAD and accepted HOME cancel both candidates.
- Automatic DECAP/CAP order: CT check, Body release check (step 14; normally immediate, it only waits when a fault left the Body held), Y Back (pull the vial in, step 2), Body grip (step 1) and hold confirmation (Open=0/Close=0 in the Ready step, E2880), Z/R unscrew or screw, Z return with the Body still held, Body release (step 13), a further 2 s wait (BODY_RELEASE_Y_DELAY_MS, step 17; 1 s before 2026-12-04), Y Forward (step 11). A Body release is complete when Open=1/Close=0 is seen (E2882 if not within 6 s); since 2026-11-25 Y Forward always waits another 2 s (1 s before 2026-12-04) after that, so the slow pneumatic jaws are clear before Y moves. ORG follows the same rule: Z to 0, Body release (ORG step 5), 2 s wait (ORG step 6), then Y Forward, so a Body left held by a fault is opened before Y moves. HOME does the same after Z is zeroed (HOME step 15 Body release, step 19 2 s wait, then Y Forward).
- Motor current: a move raises the axis to the run current. An axis is lowered to the hold current only after its standstill is confirmed (TMC2660 StandStill and TMC429 actual velocity 0) while the FSM is idle (normal completion, STOP, fault stop) or paused; STOP/PAUSE no longer drop the current during deceleration, and short stops between steps of a running sequence keep the run current.
- HOME drives Z with the run current and returns it to the hold current once Z standstill is confirmed. Its acceleration is converted to TMC429 units the same way as normal moves (pulse/s2 / 3725, clamped 1..2047); it is no longer passed raw. Y never moves while the Body grip output is on, and Z/R only move while Y is at Back with the Body held.
- HOME Z reference (2026-11-19): Z=0 is no longer the High detection point but Z_HOME_OFFSET_PULSE (1000 pulses) below it. Z coordinates taught against the old reference are now about that much lower physically, so Z positions must be re-taught after this firmware change. If the High input is still active at Z=0 (switch hysteresis larger than the offset) HOME fails with E2851 at step 17 and stays not homed; increase Z_HOME_OFFSET_PULSE in that case.
- LR alternates the full automatic DECAP and CAP sequences above, the same as standalone DECAP/CAP. After each half completes, LR rests 5 s (LR_INTERVAL_MS, 1 s before 2026-11-20) with no output or motor change before the next half; PAUSE time is excluded and the final CAP of `LR count` ends without the rest. During the rest GSTATE stays busy in the LONGRUN phase. At the start of each half LR then waits up to 3 s (CT_DETECT_WAIT_MS, PAUSE time excluded) for the CT vial sensor instead of reading it once, because Y Forward can report before the vial has settled in front of CT; it continues as soon as CT turns on and stops with E2820 only if CT stays off for the whole wait (2026-11-20).
- Unsolicited LR progress: each completed DECAP/CAP cycle pushes `LRCOUNT n` + CRLF (n = completed count, the same value as GLR completed_count) to the connected app TCP socket, and prints it on the USB console. It is not a reply to any request, so clients must ignore it while matching responses by command name; if no app socket is connected the notification is dropped (GLR still has the count).
- CAP R current (2026-11-27, replaces the 2026-11-25 DECAP raise): only during the R tightening rotation of CAP (CAP, UCAP and the CAP half of LR) the R run current is lowered to a percentage of PL RunCur[R] set by PL offset 22 (58 on the standard build; factory default 50 %: 0.9 x 50 % = 0.45, TMC2660 CS 8, about 0.34 A RMS in the 1.7 A range, about 53 % of the default current/torque) so that after the cap seats the R motor slips instead of the Body gripper (which scratched the vial). It returns to PL RunCur[R] as soon as the rotation completes, and is also restored when the FSM goes idle after STOP or a fault (kept during PAUSE so a resumed rotation continues with it). DECAP now uses PL RunCur[R] unchanged. PL/PGET still show the PL value. Verify cap tightness and R step loss on the machine and tune PL 58.
- CAP R current percent, PL offset 22 (2026-11-27): `PL 58,<percent>` sets an integer 10..100 (outside the range: error code), `PGET 58` replies `58,<percent>`; `TEACH 58` is INVALID. It is RAM only like other PL items, so send `SAVE 1` to keep it after reboot. The value is stored in the spare xPL.Decapper.ForDebug[0] word, so the EEPROM layout, size and CRC are unchanged and existing devices keep their settings and IP. Existing EEPROMs hold 0 there; any value outside 10..100 is treated as the default 50 %, which is what PGET reports. The value is read at the start of each CAP rotation, so a change applies to the next CAP. The plain `PL` list keeps its 22 entries (frame size and current PC parsing).
- CAP (CAP, UCAP and the CAP half of LR) waits 1 s (CAP_UP_DWELL_MS, step 15) after Z reaches ZCap_UpPos before starting the R rotation and Z descent. UDECAP/UCAP remain the Z/R/Cap-gripper-only unit tests. A standalone DECAP/CAP without a CT vial ends without motion; LR instead stops with E2820 so it never counts empty cycles.
- DECAP, CAP, UDECAP, UCAP and LR require HOME (homed=1). Before HOME they reply FAIL and register no operation (operation_id unchanged); HOME and manual moves stay available.
- Manual `MOVE` (2026-11-19) uses the per-axis PL speed and acceleration: Z uses ZDecapVel/ZDecapAcc (PL base+15/+14) and R uses RDecapVel/RDecapAcc (PL base+20/+19), the same values as automatic DECAP/CAP/LR. `SPEED` percent still scales the velocity. HOME keeps its fixed MOTOR_SPD_HOME_* speeds.
- Automatic DECAP and CAP pull the vial to Y Back, wait 2 s after the Y Back input is detected (Y_BACK_SETTLE_MS, step 16; 1 s before 2026-12-04, raised because the pneumatic Y was still moving when the Body gripped) and only then grip the Body.
- Gripper sensor checks (2026-12-01): every gripper step now waits for its sensor result instead of passing on time alone. CAP/UCAP/LR CAP start requires the Cap gripper to hold a cap (Open=0/Close=0) before anything moves (E2874, step 0). DECAP/UDECAP require the cap to be gripped (0/0) after CAP_GRIP_WAIT_MS before the rotation (E2872 after 5 s more, step 7), and after the Z return the cap must still be held (E2873) and, for DECAP/LR, the Body must still hold the vial (E2880) before the Body is released (DECAP step 10, UDECAP step 12). Every Body release before a Y move (DECAP/CAP start and end, HOME, ORG) must show Open=1/Close=0 within 6 s (E2882); the former time-only fallback is removed. A broken sensor wire reads like 0/0, so a disconnected Cap/Body sensor can still pass the hold checks; check GSENSOR on the machine.
- RDecapPos unit on the wire (2026-11-26): `PL`, `TEACH` and `PGET` for index base+21 (57 on the standard build) use **turns with one decimal** instead of pulses, e.g. `PL 57,2.5` or `TEACH 57,-2.5`; 0.1 turn = 23040 pulses (R_PULSE_PER_REV 230400 / 10). Values with a second decimal (2.55) or beyond ±35 turns (RDECAP_MAX_TURNS; the CAP start, one turn further, still fits the 24-bit TMC429 range) are rejected (PL: error code, TEACH: INVALID). `PGET 57` and the `PL` list reply with the value rounded to 0.1 turn (`57,2.5`). Storage (EEPROM, xPL) and motion stay in pulses, and `RPOS R`/`SAVE R` still capture and store pulses, so a taught value that is not a 0.1-turn multiple is shown rounded. The PC software must send and parse this index as turns.
- Z mm / R turns on the wire (2026-11-26): every Z value exchanged by command uses **mm** with Z_PULSE_PER_MM = 800 pulse/mm (user-measured): PL/TEACH/PGET offsets 7, 9, 10 (mm), 14 (mm/s^2), 15 (mm/s), 16..18 (mm); `MOVE A|R Z <mm>`; `GPOS Z` and `RPOS Z` replies. Input may have any decimals and is rounded to the nearest pulse (1 pulse = 0.00125 mm); replies use up to 3 decimals without trailing zeros (`PGET 52` -> `52,30`, 26100 pulses -> `32.625`), which round-trips to the same pulse. Manual R rotation uses **turns**: `MOVE A|R R <turns>` (x230400, rounded to the nearest pulse, max ±36.4 turns), and `GPOS R` / `RPOS R` reply in turns with up to 4 decimals. RDecapPos (offset 21) keeps its 0.1-turn rule above. R limits (8, 11, 12) use turns, R acceleration (19) turns/s^2 and R velocity (20) turns/s (any decimals, x230400 rounded to the nearest pulse; PGET replies with up to 6 decimals so a read value written back gives the same pulse, e.g. 50000 pulse/s -> `0.217014`, 300000 pulse/s^2 -> `1.302083`). Range is checked after rounding: the rounded pulse must be within ±8388607 for coordinates, moves and software limits (MOVE, TEACH, offsets 9-12, 16-18) and within the 32-bit range for basic limits, accelerations and velocities (offsets 7, 8, 14, 15, 19, 20, as when they were integer pulses; e.g. the R basic-limit factory default 11520000 pulses reads back as `50` and can be written again). Firmware storage (EEPROM, xPL), motion, `SAVE Z`/`SAVE R` candidates, HOME and the Z/R synchronization stay in pulses, so stored values are unchanged; only the PC software and CLI input must change units. The legacy MM2PULSE_Z (3200) define is unchanged because it still feeds the Z limit default and the HOME back-off bound.
- CAP turns one more than DECAP (2026-11-26): right before the R rotation the firmware re-zeroes the R coordinate (R stopped, velocity-mode stop, then XACTUAL write, like HOME). DECAP (DECAP, UDECAP, DECAP half of LR) starts at R=0 and turns to RDecapPos; CAP (CAP, UCAP, CAP half of LR) starts at RDecapPos + 1 turn (CAP_EXTRA_R_PULSE, same sign as RDecapPos, + when 0) and turns to 0. Example `TEACH 57,4`: DECAP 4 turns, CAP 5 turns in the opposite direction. Each operation therefore turns its full count regardless of where R stopped before (a CAP right after HOME now turns too; before this change it turned 0), and repeated operations do not accumulate R movement. The Z/R synchronization uses that rotation, so Z automatically runs slower in CAP than in DECAP for the same Z travel. A start coordinate outside the R range stops with ERROR_CODE_DECAP_LIMIT; PL/TEACH 57 is limited to ±35 turns for this reason (RPOS R/SAVE R are not, so an oversized captured value faults at CAP).
- Examples (R coordinate during DECAP then CAP): taught +3200 → 0→+3200, then +233600→0; taught -3200 → 0→-3200, then -233600→0. RDecapPos is now an absolute DECAP coordinate, replacing its previous relative-distance meaning; re-teach its direction before physical operation.
- RPOS directly reads the requested current positions and records them as SAVE candidates, including during motion and before HOME. Invalid arguments preserve earlier candidates. SAVE requires idle and validates the captured targets before applying them.
- Standard Vial Decapper wiring: Cap gripper outputs use physical DO3/DO4 (zero-based 2/3 in C) and Body gripper outputs use DO5/DO6 (zero-based 4/5, changed from DO7/DO8 on 2026-11-25): BGRIP 1 = 10, BGRIP 0 = 01, internal standby = 00. Y remains DO1/DO2. The STANOS build uses Body DO3/DO4 and Cap DO5/DO6.

### Paired capture and per-axis persistence

After HOME and completion of teaching moves, send `RPOS` without arguments. For Z=12000 pulses and R=-3200 pulses its reply body is `15,-0.0139` (Z mm, R turns; Z,R order). Send `SAVE Z` to persist 12000 as ZCap_UpPos, or `SAVE R` to persist -3200 as RDecapPos. A save uses the capture even if the axis has moved since RPOS. Axis save requires idle and validates the selected coordinate against the active and persisted limits. The EEPROM image is based on the latest verified stored record, so unrelated RAM edits are excluded. The selected RAM target changes after verified storage. NO_RPOS indicates a missing capture, RANGE indicates the active limits reject it, and FAIL indicates the persisted limits or write verification failed. The unselected candidate remains available.
