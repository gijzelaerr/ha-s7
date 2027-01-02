"""Data update coordinator for the s7 integration."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from snap7.tags import Tag, parse_tag

from .const import CONF_HOST, CONF_PORT, CONF_PROTOCOL, CONF_RACK, CONF_SLOT, DEFAULT_PROTOCOL, DOMAIN, plc_id
from .plc import TagReadError, create_client, is_connection_error, is_timeout_error

_LOGGER = logging.getLogger(__name__)

# The PLC clients are blocking and not thread-safe across concurrent
# operations, so we serialise all client access with a single asyncio lock.
# Nothing waits while holding it: a broken connection is dropped and the next
# poll or write opens a new one.
# Seconds between the attempts to release a pulse.
_RECONNECT_BACKOFF_SECONDS = (1.0, 2.0, 5.0, 10.0)
_PULSE_RELEASE_ATTEMPTS = 3


def parse_tags(inputs: list[str]) -> dict[str, Tag]:
    """Parse configured tag strings into Tag objects, keyed by original input.

    Accepts both PLC4X (``DB1.DBD0:REAL``) and nodeS7 (``DB1,R0``) syntax.
    Bare short forms like ``M7.1`` or ``IW22`` are accepted via
    ``parse_tag(..., strict=False)``.

    Array tags are rejected. Raises ValueError listing every failed input.
    """
    parsed: dict[str, Tag] = {}
    errors: list[str] = []
    for raw in inputs:
        try:
            tag = parse_tag(raw, strict=False, name=raw)
            _ = tag.size  # parse_tag accepts STRING without a length and unknown types
        except ValueError as err:
            errors.append(f"{raw!r}: {err}")
            continue
        if tag.count > 1:
            errors.append(f"{raw!r}: array tags are not supported")
            continue
        parsed[raw] = tag
    if errors:
        raise ValueError("Invalid tag(s): " + "; ".join(errors))
    return parsed


class S7Coordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Polls the PLC for configured tag values."""

    def __init__(
        self,
        hass: HomeAssistant,
        *,
        host: str,
        rack: int,
        slot: int,
        port: int,
        password: str | None,
        use_tls: bool,
        tags: list[str],
        scan_interval: timedelta,
        protocol: str = DEFAULT_PROTOCOL,
        username: str | None = None,
        certificate_fingerprint: str | None = None,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} ({host})",
            update_interval=scan_interval,
        )
        self._plc_id = plc_id({CONF_HOST: host, CONF_PORT: port, CONF_PROTOCOL: protocol, CONF_RACK: rack, CONF_SLOT: slot})
        self._client = create_client(
            protocol,
            host=host,
            rack=rack,
            slot=slot,
            port=port,
            use_tls=use_tls,
            password=password,
            username=username,
            certificate_fingerprint=certificate_fingerprint,
        )
        self._host = host
        self._parsed_tags = parse_tags(list(tags))
        # parse_tags keeps one entry per address, and every value read needs one string.
        self._tag_strings = list(self._parsed_tags)
        self._lock = asyncio.Lock()
        self._closing = False
        # Tags the PLC refused on the last poll that reached it, with the reason.
        self._failed_tags: dict[str, str] = {}
        # Diagnostic metrics
        self._read_count = 0
        self._write_count = 0
        self._last_read_latency: float | None = None
        self._connected_since: datetime | None = None
        # Operating state from the last poll; None when the PLC does not say.
        self._cpu_state: str | None = None
        self._cpu_state_refused = False

    @property
    def host(self) -> str:
        return self._host

    @property
    def plc_id(self) -> str:
        """What the unique IDs and the device of this PLC are built from."""
        return self._plc_id

    @property
    def tags(self) -> list[str]:
        """Configured tag strings, in config order (used for unique IDs)."""
        return self._tag_strings

    @property
    def parsed_tags(self) -> dict[str, Tag]:
        """Parsed Tag objects keyed by original input string."""
        return self._parsed_tags

    @property
    def failed_tags(self) -> dict[str, str]:
        """Tags the PLC could not read on the last poll, with the reason."""
        return dict(self._failed_tags)

    @property
    def read_count(self) -> int:
        """Total successful read cycles since the coordinator was created."""
        return self._read_count

    @property
    def write_count(self) -> int:
        """Total successful write operations since the coordinator was created."""
        return self._write_count

    @property
    def last_read_latency(self) -> float | None:
        """Seconds taken by the most recent read cycle, or None if no cycle yet."""
        return self._last_read_latency

    @property
    def connected_since(self) -> datetime | None:
        """Timestamp of the last successful (re)connect, or None if never connected."""
        return self._connected_since

    @property
    def cpu_state(self) -> str | None:
        """The CPU's operating state at the last poll: ``"run"``, ``"stop"`` or None."""
        return self._cpu_state

    async def async_connect(self) -> None:
        """Open the PLC connection (blocking; runs in executor)."""
        async with self._lock:
            await self.hass.async_add_executor_job(self._blocking_connect)

    async def async_disconnect(self) -> None:
        self._closing = True
        async with self._lock:
            if self._client.connected:
                await self.hass.async_add_executor_job(self._client.disconnect)

    def _blocking_connect(self) -> None:
        self._client.connect()
        self._connected_since = datetime.now(UTC)

    async def _async_update_data(self) -> dict[str, Any]:
        """Read all configured tags via the multi-variable optimizer.

        A tag the PLC cannot read is left out of the result, so only its
        entity becomes unavailable.
        """

        def _read() -> dict[str, Any]:
            if not self._client.connected:
                self._blocking_connect()
            values = self._client.read_each(list(self._parsed_tags.values()))
            self._cpu_state = self._read_cpu_state()
            return dict(zip(self._tag_strings, values, strict=True))

        async with self._lock:
            started = time.monotonic()
            try:
                result = await self.hass.async_add_executor_job(_read)
            except Exception as err:
                # A tag the PLC refuses never gets here (see read_each), so
                # this is the connection or something unexpected.
                await self._async_drop_connection()
                raise UpdateFailed(f"Failed to read PLC tags: {err}") from err
            self._last_read_latency = time.monotonic() - started
            failed = {tag: str(value) for tag, value in result.items() if isinstance(value, TagReadError)}
            self._note_failed_tags(failed)
            if failed and len(failed) == len(result):
                raise UpdateFailed(f"The PLC could not read any of the configured tags: {next(iter(failed.values()))}")
            self._read_count += 1
            return {tag: value for tag, value in result.items() if tag not in failed}

    def _read_cpu_state(self) -> str | None:
        """Ask the PLC for its operating state; runs in the executor.

        A PLC that refuses the question is not asked again until the entry is
        reloaded, so it costs one request, not one per poll. So is one that
        does not answer it at all, as a LOGO! 0BA8 does (#88). The tags have
        just been read, so its timeout is about the question, not the
        connection. A late answer would be taken for the reply to the next
        request, so the connection is opened again first.
        """
        if self._cpu_state_refused:
            return None
        try:
            return self._client.get_cpu_state()
        except Exception as err:
            timed_out = is_timeout_error(err)
            if is_connection_error(err) and not timed_out:
                raise
            self._cpu_state_refused = True
            _LOGGER.info("%s does not report its CPU state, the CPU state sensor stays unknown: %s", self._host, err)
            if timed_out:
                try:
                    self._client.disconnect()
                except Exception:  # noqa: BLE001
                    pass
                self._blocking_connect()
            return None

    def _note_failed_tags(self, failed: dict[str, str]) -> None:
        """Log a tag when it starts failing and when it reads again, not every poll."""
        for tag, reason in failed.items():
            if tag not in self._failed_tags:
                _LOGGER.warning("Cannot read %s from %s, its entity is unavailable: %s", tag, self._host, reason)
        for tag in self._failed_tags.keys() - failed.keys():
            _LOGGER.info("%s on %s can be read again", tag, self._host)
        self._failed_tags = failed

    async def _async_drop_connection(self) -> None:
        """Close the connection so the next poll or write opens a new one.

        Call with the lock held.
        """
        try:
            if self._client.connected:
                await self.hass.async_add_executor_job(self._client.disconnect)
        except Exception:  # noqa: BLE001
            pass

    def resolve_tag(self, tag_string: str) -> Tag:
        """Return the tag for a configured address, or parse an ad-hoc one."""
        tag = self._parsed_tags.get(tag_string)
        if tag is not None:
            return tag
        try:
            tag = parse_tag(tag_string, strict=False, name=tag_string)
            _ = tag.size
        except ValueError as err:
            raise ServiceValidationError(f"Invalid tag address {tag_string!r}: {err}") from err
        return tag

    async def async_write_tag(self, tag_string: str, value: Any) -> None:
        """Write a value to the tag identified by its configured address string.

        Accepts both pre-configured tags (looked up from ``parsed_tags``) and
        arbitrary addresses passed via the ``write_tag`` service. Unknown
        strings are parsed on the fly via ``parse_tag(strict=False)``.
        """
        tag = self.resolve_tag(tag_string)

        def _write() -> None:
            if not self._client.connected:
                self._blocking_connect()
            self._client.write_tag(tag, value)

        async with self._lock:
            try:
                await self.hass.async_add_executor_job(_write)
            except (TypeError, ValueError) as err:
                raise ServiceValidationError(f"Cannot write {value!r} to {tag_string}: {err}") from err
            except Exception as err:
                if is_connection_error(err):
                    await self._async_drop_connection()
                raise HomeAssistantError(f"Failed to write {tag_string}: {err}") from err
            self._write_count += 1
        await self.async_request_refresh()

    async def async_pulse_tag(self, tag_string: str, duration: float) -> None:
        """Write True, wait ``duration`` seconds, write False.

        Used for momentary commands where the PLC expects a rising/falling
        edge (``start`` / ``acknowledge`` / ``reset`` buttons). The sleep is
        asynchronous so other coordinator work can still run; the
        client-level lock is released during the wait so reads are not
        blocked. The release also runs if the pulse is cancelled.
        """
        await self.async_write_tag(tag_string, True)
        try:
            await asyncio.sleep(duration)
        finally:
            await asyncio.shield(self.hass.async_create_task(self._async_release_pulse(tag_string)))

    async def _async_release_pulse(self, tag_string: str) -> None:
        """Write False, retrying over a new connection, so the bit does not stay set."""
        for attempt in range(1, _PULSE_RELEASE_ATTEMPTS + 1):
            try:
                await self.async_write_tag(tag_string, False)
                break
            except Exception as err:
                if attempt == _PULSE_RELEASE_ATTEMPTS:
                    _LOGGER.error("Could not release pulse on %s, the bit may still be set: %s", tag_string, err)
                    raise
                async with self._lock:
                    await self._async_drop_connection()
                await asyncio.sleep(_RECONNECT_BACKOFF_SECONDS[min(attempt, len(_RECONNECT_BACKOFF_SECONDS)) - 1])
        if self._closing:  # unloaded during the pulse: the write reconnected
            await self.async_disconnect()
