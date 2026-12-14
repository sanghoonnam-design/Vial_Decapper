# Axis position shortcuts

The Test tab labels the Y valve commands as Y Forward (READY 0) and Y Backward
(READY 1). The position row below contains Origin Move, CAP UP and CAP SIDE.

- Origin Move sends only MOVE A Z 0 (R and Y stay where they are). It never
  sends HOME or ORG and does not redefine the coordinate system.
- CAP UP and CAP SIDE first read PGET base+16 and base+17 respectively and use
  the returned Z coordinate (mm, up to 3 decimals) in MOVE A Z. Cached teaching values are not
  used as the target. Firmware RAM settings are not changed or saved.
- The advertised parameter base, cached device limits and operation identity
  must be known. The firmware remains the final limit validator.
- STOP, fault, uncertain results, disconnect, tab and transport selection changes
  cancel remaining steps. Moving axes are not retried automatically.
  The upper STOP on Longrun also stops unfinished single-device motion, even if
  there are no Longrun sockets connected.

HOME and ORG remain in the lower automatic row and send only HOME / ORG.
HOME is a homing operation. ORG is handled entirely by the firmware: it
returns Z to 0, releases the body gripper and moves Y Forward; returning R to
0 is being added on the firmware side (2026-11-26). The PC never sends an extra
R move after ORG. The simulator already models ORG with R=0.
- A position button pressed while an automatic query (GSTA, GSENSOR, GPOS...)
  is waiting for its reply is not rejected: its first command is sent right
  after that reply, and the completion baseline is taken at that moment.
