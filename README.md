# Strobe GUI — E42 monitor

Calibrated (V / A) is now the default on Raw capture. The GUI assembles saved Main calibration point chunks and current scaling, matches the capture generation, and records coefficients in JSONL. Raw counts are shown with correct units until matching calibration arrives. Older GUI logs can be opened and calibrated using Load calibration reference… with a matching E42 observation JSON, provided the operator confirms same Main board and unchanged calibration and recorded generation/mask match. Earlier description of offline-only calibrated plotting below is historical.

Raw capture follows the newest complete window by default; manually selecting an older capture pauses following. Re-enable Follow latest capture to resume. E42 Main selects at most two pulse pairs per second; incomplete windows are omitted. Complete buffered captures survive unrelated sequence gaps.

E42 mode supports HMI 2.1.27 / Main 2.0.21, capabilities FF, contract 3901. No firmware change is needed.

```sh
python3 -m strobe_gui --e42 --check
python3 -m strobe_gui --e42 --port /dev/serial/by-id/usb-STMicroelectronics_STM32_Virtual_ComPort_208C39735931-if00
```

Use Open report / log for offline E42 JSON reports or GUI JSONL logs. The monitor's only serial commands are stream START and STOP (with the existing parser reset marker); it never arms, changes parameters, disarms, clears faults or acknowledges limits. Do not run the CLI recorder concurrently on the same port. Closing the GUI is NOT an output disable command.

- Measurements: BUS pre/post, peak current, capacitor/lamp energy, NEXT E, rolling power, VCE ON and VCOL OFF, with per-report pulse IDs and validity. Configured and measured timing, capacitance, calibration mask/generation and live BUS on configuration tab.
- Limits: actual reported measured/predicted energy, power and collector ON thresholds/reactions, active, latched, unknown, invalid and trip flags. Collector OFF is diagnostic only, not an additional configurable limit.
- Raw capture: complete 128-sample edge windows (2 µs/scan), raw ADC plots; optional approximate calibrated offline plots when the E42 report has matching complete baseline/final calibration and peer. Saturated/out-of-fit points are gaps. Not equivalent to a high-bandwidth scope.
- Diagnostics: Main/HMI counters, versions, state, blockers, stop reasons and raw numeric diagnostics. JSONL logging records snapshots, received changed measurement summaries, observed limit/state transitions and available capture chunks. It is not a guaranteed every-pulse recording or automated acceptance report. E42 observation CLI remains the authoritative automated recorder.
- Legacy ASCII GUI remains accessible without --e42; legacy --demo still works.

Run offline regressions with `python3 -m unittest discover -s tests -v`. GitHub Actions executes the same tests and Qt offscreen smoke. Dependencies unchanged (distribution PyQt6 and Matplotlib, no pyserial).
 
## Previous legacy documentation

# Strobe GUI — draft 0.1.0

A Linux desktop **read-only** USB CDC monitor for Strobe HMI v2.1.3 (Stage 4B). No command changes strobe parameters, starts pulses, clears faults or inhibits output. Output status is telemetry only, not an electrical safety indication. Work with independently inhibited, isolated/discharged and verified safe HV during development.

## Requirements

Use the system Python 3 with PyQt6 and Matplotlib (QtAgg). NumPy is a Matplotlib dependency. On the owner's Kubuntu machine all were detected already: Python 3.14.4, PyQt6 6.10.2, Matplotlib 3.10.7, NumPy 2.3.5. Linux `os`, `termios`, CSV and unittest are standard library; no pySerial, pyqtgraph, pandas, pip or virtual environment needed. Import detection on the owner machine was not a runtime GUI test.

From the repository root:

```bash
python3 -m strobe_gui --check
python3 -m unittest discover -s tests -v
python3 -m strobe_gui --demo
```

Demo mode displays illustrative data only, never opens a port; every demo CSV row is labelled DEMO. To connect the actual HMI, flash v2.1.3 first, close other serial clients, connect its USB data cable and run:

```bash
python3 -m strobe_gui --port /dev/ttyACM0
```

Click Connect. The serial port is opened only on explicit Connect. The owner already belongs to dialout and `/dev/ttyACM0` is group-accessible. Refresh ports if enumeration changes. The app renews streaming every 2 seconds (device lease 5 seconds). Disconnect sends STREAM STOP best effort; the lease expires if the host disappears. The HMI USB connection does not change the main UART line speed. Do not run another serial client concurrently.

## Draft features

- Measurements: all 13 raw measurements, unit scaling, invalid values, SIM/EST and recovery markers, genuine sample ages; live selectable plots, 10/60/300 s windows, pause graph. Plots use host arrival time and deduplicate sample generation within each session/group, not waveform or every pulse capture. History bounded at 6000 points per channel; no interpolation through missing data. Synthetic and genuine series separated.
- Configuration: requested versus last reported width, frequency, supply, capacitance; strict ACK, reported output state, fault mask, drive count, edit lock. No editable parameters or output controls.
- Diagnostics: HMI/main versions, counters, reset/capability masks, ADC, host malformed line count. Query once a second, stale display cleared on telemetry timeout.
- Logging: raw HMI2 CSV snapshots with UTC PC receipt, source label, masks, timestamps and generations. Preserves repeated snapshots for later filtering. File creation refuses to overwrite an existing file; close on disconnect/exit. Diagnostics logging and replay deferred. Graph pause does not pause acquisition or logging.

## Protocol and development

Canonical protocol: [HMI USB_PROTOCOL.md](https://github.com/FLRHW/Strobe_HMI_source/blob/dev2/docs/USB_PROTOCOL.md). Firmware source commit `59e1bd7fe6e95a9f44049cf2be7693c9012e23b4`, [passing CI](https://github.com/FLRHW/Strobe_HMI_source/actions/runs/49153314908). `protocol.py` defines exact ordered schemas; `transport.py` provides bounded Linux nonblocking serial transport; simulator, history, CSV logging and Qt window are separate. No inter-board packet changes.

Tests cover record schemas, malformed/fragmented lines, provenance and age, sample deduplication, CSV non-overwrite, and real Linux pseudo-terminal byte transfer. All five core tests passed in the development container; all Python modules compile. Qt itself could not be executed there (PyQt6 absent), and physical USB and GUI rendering require owner's acceptance. This is a first GUI draft, not production software. Logging uses ordinary foreground local file I/O; long disk stalls have not been profiled. No automated reconnect; reconnect manually. See docs/PROJECT_HANDOVER.md and docs/SESSION_STATE.md.
