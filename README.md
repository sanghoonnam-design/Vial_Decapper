# Vial Decapper

PySide6 controls for single-device teaching, diagnostics and multi-module Longrun.

## Device preview

The left panel shows a simplified 3D model estimated from the supplied front and
side images. Drag with the left mouse button to rotate, scroll to zoom, and
double-click to restore the default view. Dimensions are illustrative; the preview
is not connected to live machine motion.

The carriage preview slider moves the lower holder along the front/back rails.
The upright at the front of the base represents the fixed vial-presence sensor.
Travel is illustrative, and the slider never sends device commands or simulates
a measured sensor state. Double-click resets the camera only.
Enable **장비 상태 보기** to show the last fresh Y endpoint and cap-held flag
from the selected device. The holder is hidden when neither endpoint is known.

Geometry lives in `ui/device_model.py`; `ui/device_model_view.py` renders it with
PySide6 alone, without an additional 3D engine. The lightweight renderer sorts
faces by depth, so intersecting parts may show minor overlap artifacts at some angles.

## Communication controls

- Select `TCP/IP` or `UART` in the command panel before sending commands. Each
  route has its own device state and response queue. STOP is available on connection;
  motion waits for a fresh idle/error-free state and confirmed completion of the
  previous request. Disconnecting does not switch to the other connection.
- CR and LF start checked. Each checkbox appends only its selected character
  to every command, including Teaching & Motion buttons. The current firmware's
  TCP command parser requires both CR and LF to execute a command.
- TX means the local transport accepted the bytes, not that the device executed
  the command. Check RX for the device response. Logs identify the transport.
- Commands accept one printable ASCII line of up to 253 bytes before CR/LF.
  Complete newline-terminated responses are processed in order. Position values
  are updated only from the selected transport; disconnecting clears the value.
- The communication log displays and saves the most recent 10,000 lines.
- The 자동 조회 log (left of Command, split 1:1) has tabs 전체 · GSTA · GPOS · GSENSOR ·
  GLR (with `LRCOUNT`) · 기타 (VERSION, PCONFIG, PL, PGET, GERD, ...). Every line goes to
  전체 and also to its command's tab. Save writes the visible tab; Clear empties all tabs.

Positions and Z settings use the same units as the firmware commands (F/W 2026-11-26):
Z in mm (`MOVE A Z 30` = 30 mm, decimals allowed), R in turns (`MOVE R R 2.5`), and the
R DECAP target in 0.1-turn steps. CD/SL diagnostics and fault details stay in pulses.

Teaching uses `GPOS` for axis reads and `TEACH` for explicit RAM targets. On current
firmware, Read captures the two coordinates with `RPOS` when the device is homed and
idle. After HOME, ORG, READY or a MOVE finishes (also on STOP/error), the app performs the
same Read once by itself, so the next relative move or teaching value needs no extra click.
A REL Send whose last position read is older than 3 s first reads the position and then
sends the move from that fresh value (limits are checked after the read). `SAVE Z` saves
the Z CAP UP capture and is followed by a readback. There is no SAVE R button: apply a
teaching value (filled in by the read) with 적용, then press **EEPROM 저장**
(confirmation dialog; sends `SAVE 1`, which also works on firmware older than 2026-12-01)
to keep everything that was applied to RAM. The parameter editor uses the Decapper PL
indexes reported by the firmware. See
[the command contract](docs/command-integration.md) for replies, parameter codes,
legacy behavior and equipment validation limits.

- Automatic status polling uses GSTA only (2026-12-03); type `GSTATE` to see phase,
  operation id and result. Completion is the first busy=0 GSTA after the motion reply,
  which needs firmware 2026-12-03 or later (Busy=1 at acceptance). See the command
  contract for Longrun/pause details and how to switch back to GSTATE.
- **Test** shows HOME/CT readiness and the last operation result. Automatic
  CAP/DECAP requires a recent idle CT sample from schema-1 firmware. STOP is
  confirmed after the firmware reports idle; legacy firmware can report Busy
  clear only. Clearing an error never starts motion. Fault text comes from
  `ui/device_faults.py`; gripper sensor faults (E2871/E2881) and the LR CT miss (E2820)
  add a `조치:` line with what to check (2026-12-10).
- **Test** combines the former Debug controls above the automatic controls,
  showing Y limit/CT and the firmware's grip flags. Vial detection at
  Forward is retained at Back.
- **Longrun** has its own tab beside Status. Add IPv4 addresses, check modules,
  use **선택 연결**, then **횟수 시작** or **무한 시작**. All checked modules must be
  connected and ready. Each module shows its own status, count and elapsed time.
  Unchecked running modules are still monitored. **전체 STOP** and the top STOP
  on this tab stop all connected Longrun modules. CSV records include IP/port.
  **CT 무시** (next to 횟수, F/W 2026-12-07) keeps LR running when the CT vial sensor
  misses (no E2820) and the **CT미감지** column shows the GDC miss count (checks in the tooltip).
  The tooltip also shows the counts since the last LR start, each record file ends with
  `CT 미감지 (이번 실행) n회 / 확인 m회`, and **CT 초기화** sends `GDC 0` to every connected
  module so the column starts from 0 for a new test (2026-12-10).
  The checkbox is pushed to every connected module with CTIGN; firmware starts with it off.
  Release a module's single-device TCP connection before connecting it here.
  Reconnect does not restart a test. Disconnect is not a STOP command.
  Each LR start also writes a text log `DATA/<IP>_<YYYYmmdd_HHMMSS>.txt` (one file per
  module and start; `DATA` is created next to the EXE, or in the project folder when run
  from source). It keeps every reply received during the run: user commands and replies
  (LR, STOP, ...), `LRCOUNT` notices and the automatic polls GSTA, GLR, GSENSOR (read
  every second while Longrun runs) and GERD; only the TX lines of automatic polls
  are left out. Summary lines are added when the count, DECAP/CAP stage, pause or error
  changes, a sensor line at each completed cycle and right before an error, and a final
  result line (completed, STOP, error with GERD detail, or disconnect). Lines are written
  to disk once per second (error and final lines at once), about 1 MB per device per hour.
  The on-screen logs keep only the last 10,000 lines each, so the file is the full record.
  `ui/longrun_record.py`; tests redirect the folder with `VIAL_DECAPPER_DATA_DIR`.
- **상태 조회** (tab after Longrun) is a read-only live table of the selected connection's
  automatic query values with their meaning: GSTA fields (busy, enable, homed, error, code
  with GERD detail, cap/vial flags), GPOS Z/R, the 9 GSENSOR bits plus cap/body gripper
  state, GLR progress, and the S/W view (route, F/W, poll mode, last operation, pause).
  While it is shown, GSENSOR (1 s) and GPOS (1 s, 0.1 s while moving) are also polled.
  Values older than 3 s are dimmed. Opening it does not stop a running position action.
  `ui/live_status.py` builds the rows.
- **Teaching** shows requested changes after RAM readback. Position checks use
  the last verified limits. After an uncertain LOAD or factory reset, a fresh
  state reply is followed by a new read of the firmware settings.
- **Status** renders SL/CD/PL as read-only snapshots. CD target positions do not
  replace positions from GPOS/RPOS. **EXCEL SAVE** (right of PL) writes the
  last SL/CD/PL snapshots of the selected connection to one .xlsx with sheets
  정보 · SL · CD · PL (query times, F/W version, Z mm / R turns; PL values as
  numbers). Unqueried items are marked "조회 안 됨". It is written by
  `ui/xlsx_writer.py` with the standard library only (no openpyxl).
- **PL ROAD** (right of EXCEL SAVE) loads motion settings from an Excel PL sheet
  (`ui/pl_road.py`, `ui/xlsx_reader.py`). Every '값' column under the header
  row is one choice, named by the cell above it (e.g. "2mL Vial (I열)"); the
  column right of it is checked against the unit when it is '단위'. Rows are
  matched to the device by item name, so files saved on a device with another
  PL start number still fit. The dialog compares device values with the Excel
  column, checks only changed rows, lets you edit values, and refuses values
  that fail the normal input checks. Checked rows are applied in an order in
  which every step passes those checks (e.g. limits before teaching positions),
  one at a time as `PL` → `OK` → `PGET` verify; the first failure or STOP ends
  the run. Only RAM changes; after all rows verify, the app asks whether to send
  `SAVE` to EEPROM. Blank cells are never applied.

## User guide (사용 가이드)

`docs/user-guide/Vial Decapper 사용 가이드.pdf` is a 28-page Korean guide for first-time
users (2nd edition, 2026-12-14): safety, screen layout with the status-line messages and the
3D preview, connecting (TCP/UART, disconnect is not STOP), HOME → DECAP → CAP with the
automatic-run conditions, each tab (teaching rules and the EEPROM dialog, PL ROAD dialog,
Longrun status column, module IP list, CT 무시/CT 초기화 example and the verified LR error
recovery), error handling with an error-code table, logs, before/after checklists, an FAQ,
and appendices (motion settings PL 36~58, button → command table, GSTA/GSENSOR/GLR/GDC
fields, file locations, revision history).
The source is `docs/user-guide/guide.html` with screenshots in `docs/user-guide/img`.
Screenshots come from the real main window connected to the simulator, so they show
`127.0.0.1` and `F/W SIM 1.0`. After UI changes, recapture and rebuild:

```powershell
.venv\Scripts\python.exe tools\capture_user_guide.py      # about 1-2 min; windows open off-screen
.venv\Scripts\python.exe tools\build_user_guide_pdf.py    # Edge (or Chrome) headless print
```

The capture copies the shared PL Excel file to a temp folder for the PL ROAD dialog shot
(the original is never opened for writing) and deletes its temp folders at the end.
The build prints twice: it finds each table-of-contents heading in the first PDF with QtPdf,
fills the page numbers into a temporary copy, prints again, and keeps the headings as PDF
bookmarks. It reports any heading it cannot find or whose page moved.

The red numbers drawn on the screenshots match the numbered explanations in `guide.html`;
change both together.

## Tests

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Tests include a local TCP loopback server and simulated UART writes. They do not
connect to or move a physical device.

## Windows setup and run

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

## Windows EXE build

```powershell
.venv\Scripts\python.exe -m pip install pyinstaller
.venv\Scripts\python.exe tools\make_brand_assets.py      # only after changing the icon/splash design
.venv\Scripts\python.exe -m PyInstaller packaging\vial_decapper.spec --noconfirm --clean
```

The result is `dist\Vial Decapper.exe`: one file with the app icon, a start-up
splash screen shown while it unpacks, and Windows file properties. The version
comes from `APP_VERSION` in `ui/branding.py`.

## Windows path length note

If PySide6 installation fails with a path-length error, move or clone the project to a shorter path (for example `C:\dev\vial-decapper`) or enable Windows long-path support, recreate `.venv`, and run the installation command again.
