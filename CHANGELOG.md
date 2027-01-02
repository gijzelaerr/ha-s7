# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.7.0] - 2027-01-02

### Added
- A certificate fingerprint for S7CommPlus over TLS, in Setup and Reconfigure. With it, the connection is refused unless the PLC presents that certificate. Without it, any certificate is accepted as before, and the log shows the fingerprint to enter.

### Changed
- Works with the `s7commplus` release after 0.11.0, which refuses TLS when it has no way to check the PLC's certificate. **Update this integration before or together with that release:** 0.6.0 and older cannot connect over TLS with it. Connections without TLS are not affected.

### Fixed
- A PLC that does not answer the CPU state question at all, such as a Siemens LOGO! 0BA8, no longer makes every poll fail with "Receive timeout" (since 0.5.0). The question is asked once, and when it times out the CPU state sensor stays unknown and the integration reconnects and keeps reading the tags (#88).

## [0.6.0] - 2026-12-09

### Changed
- Requires `python-snap7` 3.8.0 and `s7commplus` 0.9.0.

### Fixed
These come with the new libraries and were checked on real PLCs with their own test suites, not through Home Assistant:
- On S7CommPlus without TLS, a wrong password is now refused with "invalid password" on PLCs that report the refusal with the failure flag clear, such as a CPU 1512C-1 PN with FW V2.9. Before, the connection succeeded without the access the password should give (gijzelaerr/s7commplus#267).
- S7-1500 CPUs that advertise no SessionKey, seen on FW V1.8.4, connect over S7CommPlus without TLS (gijzelaerr/s7commplus#258).
- A classic S7 tag with a bit index above 7, such as `DB1.DBX0.8`, is refused when it is entered, instead of reading a wrong bit (gijzelaerr/python-snap7#1018).

## [0.5.0] - 2026-11-30

### Added
- A user name for S7CommPlus PLCs with user management (UMAC), that is, users set up in TIA Portal. With a user name, the integration logs in with that user's name and password. The field only works with S7CommPlus over TLS; Setup and Reconfigure say so otherwise. Diagnostics redact it. Checked in Home Assistant 2026.11.3 against an S7-1500F CPU 1512SP F-1 PN (FW V4.1) and an S7-1200 CPU 1211C (FW V4.7): setup, reads, writes and a reload. A refused user name or password is reported as such, since `s7commplus` 0.8.0 raises `S7AuthenticationError` for it (gijzelaerr/s7commplus#242).
- Setup, Reconfigure and Options now say when the PLC refused the password, instead of reporting that the connection failed. This works with and without TLS; on TLS it needs `s7commplus` 0.8.0 (gijzelaerr/s7commplus#223).

### Changed
- Requires `s7commplus` 0.8.0 and `python-snap7` 3.7.0.
- The tests use Home Assistant's own `pytest-homeassistant` package (2026.11.2) instead of `pytest-homeassistant-custom-component`, which its maintainer has declared broken and which stopped at Home Assistant 2026.10.4. This moves the test environment to Home Assistant 2026.11.2 and Pillow 13.0.0. The integration itself is unchanged.

### Fixed
These come with `s7commplus` 0.8.0 and were checked on real PLCs with the `s7commplus` acceptance suite, not through Home Assistant:
- An S7-1500 with firmware V2.9 or later now connects over S7CommPlus without TLS. Before, it reset the connection right after setup (gijzelaerr/s7commplus#34).
- Writes and the SessionKey renewal work on S7-1500s on S7CommPlus without TLS (key family 00). Before, the PLC refused every write (gijzelaerr/s7commplus#248, gijzelaerr/s7commplus#250).
- Writing a STRING or WSTRING that is a member of a struct or UDT works (gijzelaerr/s7commplus#238).

## [0.4.0] - 2026-11-14

### Added
- CPU state sensor per PLC, showing Run or Stop. It is unknown where the PLC does not report its state: an S7-1200 on S7CommPlus, or a classic CPU that refuses the query. Each poll sends one more request for it. (#71)

### Changed
- Requires `python-snap7` 3.5.0, the first version that reads the real CPU state. (#71)
- Requires `s7commplus` 0.6.0.

### Fixed
- An S7-1500 on S7CommPlus without TLS no longer loses its connection every 25 minutes. The fix is in `s7commplus` 0.6.0 and was not run on a PLC.

## [0.3.0] - 2026-11-11

### Added
- Reconfigure: host, port, rack, slot, protocol, TLS and password of a PLC can be changed without removing it. Entities, their IDs and their history are kept. (#66)
- Diagnostics download with the entry configuration (password redacted), the tag list and the coordinator's read and write counters. (#66)

### Changed
- Setup tells a PLC that cannot be reached apart from a tag that cannot be read, and names the tag. (#66)
- Configure reads the tags once before saving, so a wrong address is refused there instead of failing every poll afterwards. (#66)
- The password field hides what is typed. (#66)
- `s7.write_tag` and `s7.pulse_tag` are registered when the integration loads and stay registered while no PLC is loaded; calling one for an entry that is not loaded says so. (#66)
- Numeric sensors have the measurement state class, so Home Assistant keeps long-term statistics for them and can graph them. (#68)
- `TIME`, `LTIME` and `S5TIME` sensors are durations in seconds (`23.4` with unit `s`) instead of text such as `0:00:23.400000`. Automations that compare the old text need updating. (#68)
- `DATE` sensors are dates, and `DT` and `DTL` sensors are timestamps. The PLC stores these without a time zone, so they are read as being in Home Assistant's time zone. (#68)
- HACS states the real minimum Home Assistant version, 2026.9.0. The integration has imported `probatio` since 0.1.3, and Home Assistant ships it from 2026.9.0 on, so older versions could not load it. (#68)

### Fixed
- A tag the PLC cannot read, such as one in a data block that does not exist, makes only its own entities unavailable instead of all of them. The tag is logged once, and again when it can be read. (#65)
- A failed poll no longer holds up writes and service calls for 1 to 10 seconds; the connection is closed at once and the next poll or write opens a new one. A write that fails because the connection was lost closes it too. (#65)
- The tag list in Configure can be emptied; the previous tags were filled back in. (#66)
- `write_tag` converts the value to the tag's datatype. A float such as `1e-05` was written as text and failed, and booleans and numbers from YAML or a template were turned into text first. A value that does not fit the type, such as `1.5` for an INT, is refused with a clear error. (#66)
- More than 20 tags on the classic S7 protocol no longer makes setup and every poll fail; the tags are read in groups of 20. (#64)
- The tags field in setup and Configure is a multi-line box, so tags can be entered one per line, and a failed setup step keeps what was entered instead of clearing the tag list. (#63)

## [0.2.0] - 2026-11-08

### Fixed
- The options form requires a positive scan interval; a negative one polled the PLC in a tight loop. (#42)
- The config flow closes its test connection when the test read fails. (#43)
- An address listed twice no longer makes setup retry forever. (#44)
- Tags whose type has no known size, such as `STRING` without a length, are refused when entered, instead of failing every poll. (#45)
- Failed writes raise Home Assistant errors that name the tag. (#46)
- `write_tag` keeps text such as `123` or `on` as text on string tags, and `pulse_tag` refuses anything but a BOOL. (#47)
- `pulse_tag` releases the bit when the pulse is cancelled and retries a failed release. (#48)
- String values over 255 characters show their start instead of `unknown`, and their text entity is created. (#49)
- REAL values show as the number the PLC holds: 23.1, not 23.1000003814697. (#50)
- REAL and LREAL number entities have a fractional step, and large integers stay exact. (#51)
- PLCs on one host keep their own entities and device, and two slots behind one address can both be added. Existing entries migrate and keep their entity IDs. (#52)
- Debug logging includes `s7commplus`. (#53)
- Requires `python-snap7` 3.4.0 and uses its public tag codec instead of private helpers. `S5TIME` tags are accepted and shown as a sensor; they can't be written yet. (#53, #58)
- Requires `s7commplus` 0.4.0: writes and subscriptions work on an S7-1200 without TLS, and a request that times out ends the session so the next poll reconnects. (#59)

## [0.1.4] - 2026-10-21

### Fixed
- Setup raises `ConfigEntryNotReady` when the PLC is unreachable at startup, so Home Assistant retries instead of leaving the entry in a setup error.

## [0.1.3] - 2026-10-13

### Changed
- Config and service schemas use `probatio` (as in current Home Assistant) instead of `voluptuous`.
- Dev dependencies updated (`pytest-homeassistant-custom-component` 0.13.371, `s7commplus` 0.2.0).

## [0.1.2] - 2026-10-06

### Added
- Integration icon and logo (`assets/`, and `custom_components/s7/brand/` for Home Assistant).
- The HACS validation now runs without ignoring the brands check.

## [0.1.1] - 2026-10-06

### Added
- Edit the tag list (not just the scan interval) from the integration's options dialog; entities of removed tags are cleaned up.
- The connection error now hints at PUT/GET and "Optimized block access".

### Changed
- Array tags (for example `REAL[5]`) are rejected during validation instead of producing broken entities.
- Development environment moved to Python 3.14 and the dev lockfile updated to patched dependency versions.

## [0.1.0] - 2026-10-06

First release.

### Added
- Config flow for Siemens S7 PLCs: host, rack, slot, TCP port, protocol, TLS, password and tag list, with a connection test. Scan interval is set in the options flow (default 30 s).
- Two wire protocols behind one interface:
  - `legacy`: classic S7 (PUT/GET) via [python-snap7](https://github.com/gijzelaerr/python-snap7) for S7-300/400 and S7-1200/1500 with PUT/GET enabled.
  - `s7commplus`: S7CommPlus (V1/V2/V3, optional TLS and password) via [s7commplus](https://github.com/gijzelaerr/s7commplus) for S7-1200/1500 with PUT/GET disabled.
- Tag addressing in PLC4X (`DB1.DBD0:REAL`, `M10.5:BOOL`) and nodeS7 (`DB1,R0`, `IW22`) syntax.
- Entity platforms chosen from each tag's area and datatype: `sensor`, `binary_sensor`, `switch`, `number` and `text`.
- Batched reads: one multi-variable request per poll on both protocols.
- Services `s7.write_tag` and `s7.pulse_tag`.
- Diagnostic sensors (disabled by default): read count, write count, last read latency and connected-since.
- Automatic reconnect with bounded backoff when the PLC connection drops.
- Test suite running against the python-snap7 and s7commplus server emulators.

### Known limitations
- S7CommPlus has only been tested against an emulator, not a physical PLC. TLS and password authentication, and the M/I/Q areas over S7CommPlus, are untested.
- Tags use absolute byte-offset addressing. On S7-1200/1500, data blocks must have "Optimized block access" turned off; symbolic access to optimized blocks is not implemented.

[Unreleased]: https://github.com/gijzelaerr/ha-s7/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/gijzelaerr/ha-s7/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/gijzelaerr/ha-s7/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/gijzelaerr/ha-s7/compare/v0.1.4...v0.2.0
[0.1.4]: https://github.com/gijzelaerr/ha-s7/compare/v0.1.3...v0.1.4
[0.1.3]: https://github.com/gijzelaerr/ha-s7/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/gijzelaerr/ha-s7/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/gijzelaerr/ha-s7/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/gijzelaerr/ha-s7/releases/tag/v0.1.0
