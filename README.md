<p align="center"><img src="assets/logo@2x.png" alt="S7 PLC" height="96"></p>

# ha-s7 — Home Assistant integration for Siemens S7 PLCs

[![Validate](https://github.com/gijzelaerr/ha-s7/actions/workflows/validate.yml/badge.svg)](https://github.com/gijzelaerr/ha-s7/actions/workflows/validate.yml)
[![Lint](https://github.com/gijzelaerr/ha-s7/actions/workflows/lint.yml/badge.svg)](https://github.com/gijzelaerr/ha-s7/actions/workflows/lint.yml)
[![Test](https://github.com/gijzelaerr/ha-s7/actions/workflows/test.yml/badge.svg)](https://github.com/gijzelaerr/ha-s7/actions/workflows/test.yml)
[![hacs_badge](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://github.com/hacs/integration)

Read and write tags on a Siemens S7 PLC (S7-300, S7-400, S7-1200, S7-1500) as Home Assistant sensors, binary sensors, switches, numbers and text entities.

Two wire protocols are supported, both pure Python with no native dependencies:

- **Legacy S7 (PUT/GET)** via [python-snap7](https://github.com/gijzelaerr/python-snap7) — S7-300/400, and S7-1200/1500 with PUT/GET access enabled.
- **S7CommPlus** via [s7commplus](https://github.com/gijzelaerr/s7commplus-python) — S7-1200/1500 where PUT/GET is disabled (V1, V2 with TLS, V3).

---

## Features

- **S7-300/400/1200/1500** — classic S7 or S7CommPlus, no native libraries needed
- **Industry-standard addressing** — PLC4X / Siemens STEP7 syntax (`DB1.DBD0:REAL`, `M10.5:BOOL`, `I0.0:BOOL`)
- **Entities chosen automatically** from each tag's area and datatype:
  | Tag area | Datatype | Entities |
  |---|---|---|
  | `I` (input) | `BOOL` | `binary_sensor` |
  | `DB`, `M`, `Q` | `BOOL` | `switch` (writable) |
  | `DB`, `M`, `Q` | numeric | `sensor` + `number` (writable) |
  | `DB`, `M`, `Q` | `STRING`, `WSTRING` | `sensor` + `text` (writable) |
  | `I`, or any area | numeric, `DATE`, `TIME`, … | `sensor` (read-only) |
- **All S7 types** — `BOOL`, `BYTE`/`SINT`/`USINT`, `INT`/`UINT`/`WORD`, `DINT`/`UDINT`/`DWORD`, `REAL`, `LREAL`, `LINT`/`ULINT`, `STRING[n]`, `WSTRING[n]`, `DATE`, `TIME`, `S5TIME` (read-only), `TOD`, `DT`, `DTL`, `LDT`, `LTIME`, `LTOD`
- **Sensors Home Assistant understands** — numeric sensors are measurements (so they get statistics and graphs), `TIME`/`LTIME`/`S5TIME` are durations in seconds, `DATE` is a date, and `DT`/`DTL` are timestamps. The PLC stores `DT` and `DTL` without a time zone; they are read as being in Home Assistant's time zone.
- **Batched reads** — multi-variable requests on the legacy protocol and for DB tags on S7CommPlus (other S7CommPlus areas are read one at a time)
- **TLS + password authentication** — S7CommPlus V2/V3 on S7-1200/1500, with an access-level password or a user name and password (user management, UMAC)
- **CPU state sensor** — shows whether the PLC is in Run or Stop. An S7-1200 on S7CommPlus does not report its state, and neither does a classic CPU that refuses the query; the sensor is then unknown.
- **Diagnostic sensors** — read/write counters, read latency and connected-since per PLC (disabled by default; enable them on the device page)
- **`write_tag` and `pulse_tag` services** for automations

## Installation

### HACS (recommended)

The integration is in the default HACS list:

1. In HACS, search for **Siemens S7 PLC** and download it.
2. Restart Home Assistant.
3. **Settings → Devices & Services → Add Integration** → *Siemens S7 PLC*.

Home Assistant installs the required Python packages (`python-snap7`, `s7commplus`) itself on the first start.

### Manual

Download the latest release from the [releases page](https://github.com/gijzelaerr/ha-s7/releases) and copy the `custom_components/s7` folder into your Home Assistant configuration directory, so that you end up with `<config>/custom_components/s7/manifest.json`. Restart Home Assistant, then add the integration as above.

## Configuration

The integration is configured entirely through the HA UI. During setup:

| Field | Description | Default |
|---|---|---|
| Host | PLC IP address | — |
| Rack | Rack number (usually 0 for S7-1200/1500) | `0` |
| Slot | Slot number (usually 1 for S7-1200/1500) | `1` |
| TCP port | S7 port | `102` |
| Protocol | `legacy` (classic S7 / PUT/GET) or `s7commplus` (S7-1200/1500) | `legacy` |
| Use TLS | S7CommPlus V2/V3 only (S7-1200 FW ≥ 4.3 / S7-1500 FW ≥ 2.9) | off |
| Certificate fingerprint | SHA-256 fingerprint of the PLC's certificate, S7CommPlus with TLS only. When empty, any certificate is accepted and the log shows the fingerprint to enter | — |
| User name | User for a PLC with user management (UMAC); S7CommPlus with TLS only | — |
| Password | PLC legitimation password, or the user's password with a user name (S7CommPlus only) | — |
| Tags | Newline- or semicolon-separated PLC4X or nodeS7 addresses | — |

Rack and slot are only used by the legacy protocol.

### Choosing a protocol

- **S7-300/400**: use `legacy`.
- **S7-1200/1500 with PUT/GET enabled** (TIA Portal → CPU properties → Protection & security → Connection mechanisms → "Permit access with PUT/GET communication from remote partner"): `legacy` works and is the best-tested path.
- **S7-1200/1500 with PUT/GET disabled**: use `s7commplus`, enable TLS and enter the PLC password where the firmware requires it. A PLC with user management (UMAC) needs a user name as well; leave it empty for an access-level password. Enter the certificate fingerprint as well: without it, someone on the network can pose as the PLC and read the password. S7CommPlus support is new and has so far only been tested against an emulator, so please report problems.

On S7-1200/1500, tags are addressed by absolute byte offset, so each data block you read must have **"Optimized block access" turned off**. Symbolic access to optimized blocks is not supported yet.

The **scan interval** (default 30 s) and the **tag list** can be changed later via the integration's *Configure* (options) dialog. Saving reloads the integration, and entities of removed tags are deleted. Array tags (for example `REAL[5]`) are not supported and are rejected.

### Example tag list

```
DB1.DBD0:REAL
DB1.DBW4:INT
DB1.DBX6.0:BOOL
M10.5:BOOL
I0.0:BOOL
Q0.0:BOOL
DB1:10:STRING[20]
DB1,R8
```

See [python-snap7's tag docs](https://python-snap7.readthedocs.io/en/latest/API/tags.html) for the full address syntax.

## Services

Both services take the config entry of the PLC to act on. In the UI (**Developer tools → Actions**, or an action in an automation) pick the PLC from the **Config entry** list. In YAML, `entry_id` is that entry's ID: pick the PLC in the UI and switch to YAML mode to see it. `tag` accepts any PLC4X or nodeS7 address, whether or not it is configured as an entity.

### `s7.write_tag`

```yaml
service: s7.write_tag
data:
  entry_id: "<config entry id>"
  tag: "DB1.DBW6:INT"
  value: 1500
```

### `s7.pulse_tag`

Writes `True`, waits, then writes `False` — for momentary commands such as start or acknowledge.

```yaml
service: s7.pulse_tag
data:
  entry_id: "<config entry id>"
  tag: "M10.0:BOOL"
  duration: 0.5
```

## Requirements

- Home Assistant ≥ 2026.9 (which runs on Python ≥ 3.14.2)
- python-snap7 ≥ 3.8.0 and s7commplus ≥ 0.9.0 (installed automatically by Home Assistant)

## Development

```bash
git clone https://github.com/gijzelaerr/ha-s7
cd ha-s7
uv sync --group dev
uv run pre-commit install
uv run pytest
```

The tests spin up the python-snap7 and s7commplus server emulators and exercise the full config flow → coordinator → entity chain. No physical PLC is required. The Home Assistant test harness only runs on Linux/macOS; on Windows use WSL.

## Related projects

This project is one of a family of open-source Siemens S7 libraries and tools:

**Classic S7 (S7-300/400, and PUT/GET on S7-1200/1500)**

- [python-snap7](https://github.com/gijzelaerr/python-snap7): Python client, server emulator and tools (`pip install python-snap7`).
- [s7-lean](https://github.com/gijzelaerr/s7-lean): Lean 4 implementation with machine-checked codec properties; its conformance corpus checks python-snap7.

**S7CommPlus (S7-1200/1500)**

- [s7commplus-python](https://github.com/gijzelaerr/s7commplus-python): Python client and server emulator (`pip install s7commplus`); the behavioural reference for the other implementations.
- [s7commplus-lean](https://github.com/gijzelaerr/s7commplus-lean): Lean 4 implementation with machine-checked codec properties; its conformance corpus checks the other implementations.
- [s7commplus-c](https://github.com/gijzelaerr/s7commplus-c): C11 client with a header-only C++17 wrapper.
- [s7commplus-go](https://github.com/gijzelaerr/s7commplus-go): Go client.
- [s7commplus-rust](https://github.com/gijzelaerr/s7commplus-rust): Rust client.
- [s7commplus-java](https://github.com/gijzelaerr/s7commplus-java): Java client.

**Applications, research and test material**

- [s7-ground-truth](https://github.com/gijzelaerr/s7-ground-truth): TIA Portal test project with expected values, for checking S7 client libraries against real PLCs.
- [s7commplus-research](https://github.com/gijzelaerr/s7commplus-research): Research behind the V1 SessionKey implementation of s7commplus-python.

## License

MIT; see [LICENSE](LICENSE).
