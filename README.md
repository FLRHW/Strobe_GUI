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
