# ELM327 Diagnostic Studio

Windows-focused Python/Tkinter application for standard OBD-II/EOBD diagnostics over Bluetooth Classic SPP (virtual serial COM), USB serial and Wi-Fi TCP. Includes a simulator for offline testing. No cloud service or account required.

## Quick start (Windows 10/11)

1. Install Python 3.10–3.13 from python.org, including Tcl/Tk and the Python launcher.
2. Extract the entire ZIP to a writable folder.
3. Run `install.bat`, then `run.bat`.
4. To create a standalone executable, run `build.bat`. Output: `dist\ELM327_Diagnostic_Studio.exe`. Build on Windows; the executable is not included in the ZIP.
5. Choose **Simulator** and Connect to try the workflow without a car.

Manual commands: `python -m pip install -r requirements.txt`, `python app.py`, `python -m unittest -v test_obd`.

## Connecting a vehicle

Park safely and apply the parking brake. Insert the adapter in the vehicle OBD-II socket. Turn ignition on. Do not operate the computer while driving. Start the engine only where appropriate and with safe ventilation.

| Transport | Configuration |
|---|---|
| Bluetooth Classic SPP | Pair in Windows Bluetooth settings; consult adapter instructions for pairing PIN. In Bluetooth settings > More Bluetooth settings > COM Ports, identify outgoing COM. Select port, typically 38400 baud; try the adapter's documented rate. |
| Wi-Fi TCP | Join the adapter's Wi-Fi network. Enter adapter IP and TCP port, frequently `192.168.0.10:35000` but not guaranteed. No virtual COM bridge needed. |
| USB serial | Install adapter's USB serial driver if needed, select assigned COM port and baud. |
| Simulator | Select and connect without hardware. All results synthetic. |

BLE-only (Bluetooth Low Energy/GATT) dongles are not supported. Wi-Fi and Bluetooth are distinct adapter variants; the linked Skroutz listing is Wi-Fi. The application cannot convert a Wi-Fi-only adapter to Bluetooth. Close other diagnostic apps before connecting. Disconnect adapter after use to reduce battery drain/security exposure.

## Features

- Automatic ELM initialization, protocol negotiation, supported PID bitmap discovery (SAE J1979 Mode 01, PID ranges 01–60 hex).
- 35 decoded standard PIDs plus adapter voltage via ATRV. Engine RPM, speed, coolant/oil temperature, load, throttle, fuel trims, fuel pressures, intake pressure, airflow, lambda command, ECU supply voltage, fuel level/rate, and more. Actual availability varies by vehicle.
- Five dashboard cards, selectable sensor table, and rolling 120-second trend plot. Double-click supported PID rows while stopped; select fewer PIDs for faster updates. No data displays as an em dash rather than zero.
- CSV recording of selected parameters, units, ISO 8601 timestamp, and connection source; readable in Excel. Each row represents a sequential sweep, not synchronized samples. The interval is a target minimum, not a guaranteed sample rate. Diagnostic requests pause polling.
- Stored (03), pending (07), permanent (0A) DTC reading. Local small common-code dictionary; unknown codes still shown exactly. No positive reply is distinguished from a valid zero-code response.
- Mode 04 emission DTC clearing only after user confirmation; positive acknowledgement checked; re-reads faults and readiness. Does not clear proprietary systems or permanent codes. Clearing removes freeze frame and resets emissions monitors; save evidence before clearing.
- MIL/monitor readiness via 0101, spark/compression ignition decoding, VIN via 0902, freeze frame 00 via Mode 02 for selected standard PIDs.
- JSON diagnostic report and timestamped raw communication trace. Reports can include VIN; protect identifying data.
- Single background I/O worker; Tkinter GUI stays responsive while communicating. Disconnect may take until current command timeout.

## Example: Skoda / VW Group

Generic EOBD engine/emissions data and DTCs should be accessible on compliant vehicles, including recent TSI vehicles. No guarantee for any particular PID or clone. Full VAG module scans, ABS, airbags, service interval resets, coding/adaptations, immobilizer operations, component tests and manufacturer-specific UDS are not implemented. Use an appropriate manufacturer-capable diagnostic system for those tasks.

## Verification and limitations

Software tested with decoder fixtures, loopback TCP mock and integrated simulator. Real Bluetooth, USB, Wi-Fi hardware and vehicle ECUs have not been tested; Windows EXE build must be performed on Windows. Do not use the software as sole basis for safety-critical vehicle diagnosis. A DTC indicates a detected condition, not necessarily a failed component. The program does not bypass inspection systems.

ELM header-off auto-formatting is used. It supports plain and indexed multi-frame responses, rejects detected incomplete/interleaved blocks, and uses the first valid matching response for numeric data; it does not identify originating ECUs, guarantee multi-ECU completeness or support all clone response formats. Standard legacy protocols 1–5 and CAN 6–9 are recognized; non-OBD protocols are excluded. Older vehicles may not support permanent codes or VIN. If connection or parsing fails, inspect the trace, verify adapter settings, or use a known-quality scanner. For missing sensor values check supported PID list. If data are slow, select fewer PIDs. Adapter voltage is not a calibrated battery measurement.

## Files

- `app.py` — Tkinter GUI, worker, graphs, logging, export, help.
- `obd_core.py` — serial/TCP transport, ELM327 protocol, PID and DTC decoders, simulator.
- `test_obd.py` — unittest decoder and loopback TCP tests.
- `requirements.txt` — pyserial; Tkinter is included in typical Windows Python distributions.
- `install.bat`, `run.bat`, `build.bat` — Windows scripts.

## Technical references

- ELM Electronics, ELM327 datasheet: https://www.elmelectronics.com/wp-content/uploads/2017/01/ELM327DS.pdf
- Standard OBD-II service/PID reference: https://en.wikipedia.org/wiki/OBD-II_PIDs
- OBD-II service response formats: https://icanhack.nl/knowledge-base/diagnostics/obd-ii/
- Wi-Fi adapter setup: https://www.carscanner.info/wifi/

No affiliation with ELM Electronics or vehicle manufacturers.
