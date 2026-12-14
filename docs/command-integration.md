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

GSTA-only status polling (2026-12-03, `AUTO_STATUS_POLL` in `ui/device_session.py`):
the app now polls GSTA every 0.5 s and after each acknowledgement, also on schema-1
firmware; GSTATE is sent only when the user types it, and its reply is logged without
changing the tracked state. Since firmware 2026-12-03 sets Busy=1 when a motion is
accepted, the first GSTA after the acknowledgement that reads busy=0 means the motion
ended: error=1 is a fault, otherwise completion (STOP is recognized from the STOP the
PC sent). Without operation id/result/phase the PC uses the LR acknowledgement to
start GLR polling and GLR + a final idle GSTA for the Longrun count, tracks pause from
the PAUSE/RESUME replies and GLR, and allows PAUSE only during DECAP, CAP or LR it sent.
Firmware older than 2026-12-03 can report busy=0 right after the acknowledgement;
with it, set `AUTO_STATUS_POLL = "GSTATE"` to return to operation-id correlation.

## Commands
All replies start with the received command name and end in CRLF.
Failures use INVALID, UNSUPPORTED, RANGE, BUSY, FAIL or an E#### code.

| Request | Reply body / behavior |
|---|---|
| PCONFIG | 1,base |
| MOVE A\|R Z mm / MOVE A\|R R turns | OK; absolute/relative move. Z in mm, R in turns (revolutions), decimals allowed; F/W rounds to the nearest pulse |
| GPOS Z / GPOS R | axis,value (Z mm up to 3 decimals, R turns up to 4 decimals, e.g. `GPOS R,-0.0139`); pure read, never changes the legacy teaching candidate |
| RPOS / RPOS Z / RPOS R | `Zmm,Rturns` or the single axis value; captures both teaching coordinates or the specified axis (the capture itself stays in pulses inside F/W) |
| PGET index | index,value from current RAM (units below); float values retain 32-bit precision |
| TEACH index,value | OK after changing a whitelisted RAM target; Z offsets in mm, offset 21 in turns (0.1 step); validates idle state and limits |
| SAVE 1 / SAVE | OK / FAIL after backup/main EEPROM CRC and exact readback; ignores legacy RPOS candidate. Bare SAVE is identical to SAVE 1 from F/W 2026-12-01 (earlier firmware replies INVALID, so the app sends SAVE 1) |
| SAVE Z / SAVE R | Saves the corresponding RPOS capture (exact pulses) as Z CAP UP or R DECAP; the app follows OK with PGET |
| LOAD | OK HOME_REQUIRED / FAIL; validated settings apply to RAM/drivers under maintenance lock |
| GSTATE | busy,homed,error,paused,phase,idle,error_code,operation_id,result |
| GSTA / ST | busy,enable,homed,error,error_code[,isGripCap,isGripBody,isVialDetect] · F/W 2026-12-03: isGripBody = both Body sensors off (body held), isVialDetect = last CT at Y Forward. Older firmware sends 7 fields whose 7th value is the vial flag; the PC reads both forms. |
| GSENSOR | CT,ZHigh,ZLow,YForward,YBack,CapOpen,CapClose,BodyOpen,BodyClose (every field 1 = detected; limits inverted for display since F/W 2026-11-20) |
| LR count | LR acknowledgement; count 1..1000000, completes after the final full CAP cycle |
| GLR | completed_count,limit,cap_decap_phase,paused,busy |
| GDC / GDC 0 | miss_count,check_count,ignore_mode (F/W 2026-12-07). Counts automatic DECAP/CAP starts, including each LR half, where CT was not detected; GDC 0 clears both counts first. RAM only, cleared at power-on. ignore_mode = CTIGN value. The Longrun tab polls it every 2 s and shows the miss count in the "CT미감지" column (checks in its tooltip). Since 2026-12-10 the app also keeps the GDC value at each LR start: the tooltip shows the counts since the last LR start, the record file adds `CT 미감지 (이번 실행) n회 / 확인 m회` right after the end line (one more GDC is read after the end, waiting up to 3 s), and the "CT 초기화" button sends `GDC 0` to every connected module between automatic polls (also while running) |
| CTIGN / CTIGN 0\|1 | LR CT ignore mode, reply 0 or 1 (F/W 2026-12-07). 1: an LR half whose CT is still not detected after the 3 s wait keeps running instead of stopping with E2820, and the miss is counted for GDC. Accepted while running; applies from the next LR half. Off at power-on; standalone DECAP/CAP are not affected. The Longrun tab's "CT 무시" checkbox keeps every connected module at the checked value |
| SL | STATE=<GSTATE fields>;SENSOR=<GSENSOR fields> |
| CD | TARGET_Z=value;TARGET_R=value;SPEED=value;LR=<GLR fields> |
| PL | All 22 Decapper index,value pairs separated by semicolons |
| PL index,value | OK, then Python requests PGET index to read back RAM |

GSTATE result: 0 none, 1 accepted/running, 2 completed, 3 stopped, 4 fault.
CD target fields contain the last MOVE request values in **pulses** (not converted).
They can be relative increments, and CD does not include the MOVE mode. SL and GERD
fault conditions also stay in pulses. The app converts them for display only: the Status
table shows CD targets in mm / turns, and E2810 limit details show mm / turns with the
original pulse of the target or position in parentheses.
Operation id is incremented at request registration. Phase numbers are the firmware
FSM enums, not percentages. Sensor bits are electrical observations, not inverted
logical ON values. GLR counts complete DECAP/CAP pairs. Limit 0 means legacy unlimited LR.
USB CLI keeps its detailed SL/CD/PL console output and also returns the summary.
The PC reads GSTA grip flags separately from GSTATE, so GSTA does not overwrite
motion identity or idle status when schema 1 is active. The firmware infers cap
held from both cap switches reading 0 and retains the last CT reading made at
Y Forward as the body flag. The PC does not infer vial presence from gripper
output. Y arrival is active-low; READY 0 is Forward and READY 1 is Back.
The UART control can open a COM port, but separate RS232 command handling is not
started by the current firmware. Check for a valid device handshake.

## Decapper parameter offsets from advertised base

| Offset | Field / unit |
|---|---|
| 0,1 | Z/R running current (A, float) |
| 2,3 | Z/R maximum current code: 0=3.1 A range, 1=1.7 A range |
| 4,5 | Z/R hold current percentage, 0..100 |
| 6 | Resolution code 0..8: 51200,25600,12800,6400,3200,1600,800,400,200 pulses/revolution |
| 7,8 | Z basic position limit (mm) / R basic position limit (turns, ≥0) |
| 9,10 | Z negative/positive software limits (mm) |
| 11,12 | R negative/positive software limits (turns, negative < positive) |
| 13 | Software limits enabled, 0/1 |
| 14,15 | Z acceleration (mm/s^2) / velocity (mm/s) |
| 16,17,18 | Z cap upper / side / origin position (mm) |
| 19,20 | R acceleration / velocity (turns/s^2 > 0, turns/s) |
| 21 | R DECAP turns (0.1 step only, ±35; CAP turns one more, firmware 2026-11-26) |
| 22 | CAP R current, integer 10~100 % of the R run current (PL 58 on base 36, firmware 2026-11-27). Not in the full `PL` reply: the app reads it once with `PGET` after each `PL` query when idle; firmware that answers `UNSUPPORTED` marks it unsupported and PL ROAD skips it |

### Units on the wire (F/W 2026-11-26)
The firmware converts internally: Z_PULSE_PER_MM = 800 (1 pulse = 0.00125 mm),
R_PULSE_PER_REV = 230400. The app uses the same units as the device so a value typed
in a Teaching field and the same number typed in the command console (`MOVE A Z 30`)
mean the same thing.

- Z values (offsets 7, 9, 10, 14..18, MOVE Z, GPOS/RPOS Z): mm, any decimals on input.
  Replies have up to 3 decimals without trailing zeros (24000 pulses → `30`,
  26100 → `32.625`, -1000 → `-1.25`, 300000 pulse/s^2 → `375`).
- MOVE R and GPOS/RPOS R: turns, decimals allowed on input (×230400, nearest pulse,
  max ±36.4 turns = ±8388607 pulses); replies have up to 4 decimals (`-0.0139`).
- Offset 21: turns with one decimal. `2.55` is rejected (TEACH → INVALID, PL → E2110).
  PGET 21 shows the stored pulses rounded to 0.1 turn (`2.5`, `-0.5`, `3.0`).
- After `SAVE Z` the app compares the PGET value with the capture at pulse resolution;
  after `SAVE R` it rounds the capture to 0.1 turn before comparing, because the
  firmware stores the exact captured pulses but reports offset 21 in 0.1 turns.
- RAM readback after PL/TEACH also compares Z at pulse resolution (12.3456 mm →
  9876 pulses → `12.345`) and offset 21 at 0.1 turn.
- Offsets 8, 11, 12, 19, 20: turns (·turns/s, ·turns/s^2), firmware build 2026-11-26 18:48.
  Decimals allowed on input (×230400, nearest pulse);
  replies have up to 6 decimals without trailing zeros (100000 pulses → `0.434028`,
  50000 pulse/s → `0.217014`), so sending a read value back gives the same pulses.
  RAM readback compares these at pulse resolution. The app sends them unchanged.
  Firmware older than that build exchanged these offsets as integer pulses.
- Range checks (firmware build 2026-11-26 18:57, mirrored by the app and the simulator)
  are made on the rounded pulse: `|lround(value × unit)| ≤ limit`, so a PGET value sent
  back is always accepted (e.g. `36.408885` turns = 8388607.1 → 8388607).
  Coordinate limit ±8388607 pulses: MOVE Z/R, TEACH 16..18, PL 9..12, 16..18.
  32-bit limit ±2147483647 pulses: PL 7, 8, 14, 15, 19, 20 (an R basic limit factory
  value of 50 turns = 11520000 pulses can be read and written back). The app still keeps
  PL 7 (Z basic limit) within ±8388607 because the firmware refuses Z moves above that.
- The codes 2..6, 13 stay integers; the editor rejects decimals.
- The 3D view uses GPOS values directly: Z height = Z mm / Z side position mm,
  R angle = turns × 360°.

TEACH permits offsets 16,17,18,21 only. Status shows the 22 Decapper fields.
Teaching provides dedicated controls for the four targets and a parameter editor
for the position limits, acceleration and velocity. The F/W validates parameter values.
Position preflight for Z uses current RAM basic limits intersected with enabled software
limits, compared at pulse resolution like the firmware. R is a rotary axis: like the
firmware it accepts any TMC429 coordinate in ±8388607 pulses (±36.4 turns) and ignores
offsets 8, 11 and 12 for motion and teaching (the editor still requires R negative < positive).
REL MOVE also requires a recently read position to calculate the endpoint;
firmware remains the final validator.
Relative movement and copying a teaching position require a position read while
idle. Motion and STOP invalidate previous readings. A limit with an unverified
write cannot be used for a move's position check. An uncertain LOAD or factory
reset clears the cached settings. The app reads PL again after idle is confirmed.

Applying a parameter changes RAM. SAVE 1 confirms saving the whole configuration.
Current/resolution changes may require SAVE 1 followed by LOAD or reboot and a new HOME.
LOAD reinitializes driver coordinates, so the previous home reference is invalid.
On current firmware, Teaching uses RPOS while homed and idle, and GPOS for other
axis reads. Each SAVE button persists its captured axis.

## Screen and verification
Tabs are Test / Teaching / Status / Longrun. Status contains only SL/CD/PL.
The Longrun tab offers separate buttons: Unlimited Start sends plain LR and works
with legacy firmware; Count Start sends LR count and requires schema 1. STOP ends
either mode. Completed count is read from GLR on schema-1 firmware, increasing
once per finished DECAP/CAP pair; legacy firmware still counts internally but cannot
provide the new GLR display.
Test contains individual Y/gripper/unit tests and sensor reads above the automatic
controls. Y Forward and Y Backward send READY 0 and READY 1.

Longrun has editable IPv4 rows and a shared port (default 8000). Check modules,
connect them, and wait for firmware readiness before starting. Each endpoint has
its own TCP socket, state tracker, receive buffer, progress and history. Every
checked module must be ready before batch start; transmission failures are reported
per module and never trigger motion replay. Starts are not mechanically synchronized.
Unchecked connected modules continue to be monitored. Selected STOP targets checked
connections; All STOP, including the shared top STOP while this tab is selected,
targets every connected Longrun module. Main single-device connection is separate.
Duplicate endpoints, including one connecting in the main bar, are rejected:
release the existing connection before changing control workspaces.
Connection loss leaves stopping unconfirmed. Reconnect sends only read-only
discovery. Module-tagged logs and CSV records identify IP and port.
The upper Teaching & Motion panel uses a 60:40 starting ratio with Command,
subject to the page minimum sizes. Motion tabs have no scroll areas. State/F/W/API appear in a small
single line; full state is also available as a tooltip. Minimum window size is 1000x820.

The PC separates transmission, acceptance and firmware-reported completion.
Automatic CAP/DECAP is gated on HOME and a recent idle CT sample. Firmware can
still return completion without moving if prerequisites change after the sample,
so the PC labels that result as a firmware reply. GLR supplies the final count
after terminal GSTA (GSTATE when polling GSTATE); a lost reply or connection leaves the final count unknown.
The PC never retries motion or sends STOP just because the connection drops.

Software tests run with:
`.venv/Scripts/python.exe -m unittest discover -s tests`.

Firmware host tests run with Python and a C compiler:
set ZIG_EXE to Zig 0.13.0, then run every `tests/safety/test_*.py`.
They exercise real parser/handlers/FSM with mocked hardware, including 1000 long-run
cycles, 28 pause/resume phase cases, serial framing and EEPROM failure paths.
STM32 ARM compile/link is separately checked. These are offline tests: mechanical
motion, live sensor polarity, real EEPROM persistence and flashing require equipment validation.
