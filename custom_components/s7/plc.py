"""PLC client backends for the s7 integration.

Two wire protocols are supported behind one small interface:

* ``legacy``     - classic S7 (PUT/GET) via ``python-snap7``. Works on
  S7-300/400 and on S7-1200/1500 with PUT/GET access enabled.
* ``s7commplus`` - S7CommPlus (V1/V2/V3) via ``s7commplus``, for S7-1200/1500
  CPUs where PUT/GET is disabled.

Both backends are blocking and are only ever called from the executor.
Tags use absolute (byte-offset) addressing, so S7-1200/1500 data blocks must
have "Optimized block access" turned off.
"""

from __future__ import annotations

import inspect
import logging
from typing import Any, Protocol

from s7commplus import Client as CommPlusClient
from s7commplus import error as commplus_error
from s7commplus.protocol import DataType, Ids
from snap7 import error as legacy_error
from snap7.client import Client as LegacyClient
from snap7.tags import Tag, decode_tag, encode_tag
from snap7.type import Area

from .const import CPU_STATE_RUN, CPU_STATE_STOP, PROTOCOL_LEGACY, PROTOCOL_S7COMMPLUS

_LOGGER = logging.getLogger(__name__)

# Native object RIDs of the non-DB memory areas in S7CommPlus.
_AREA_RIDS: dict[Area, int] = {
    Area.PE: Ids.NATIVE_THE_I_AREA_RID,
    Area.PA: Ids.NATIVE_THE_Q_AREA_RID,
    Area.MK: Ids.NATIVE_THE_M_AREA_RID,
}

# S7CommPlus wants the wire datatype of the target on writes. Everything
# not listed here (strings, times, arrays, ...) is written as a raw BLOB.
_WRITE_DATATYPES: dict[str, DataType] = {
    "BOOL": DataType.BYTE,  # read-modify-write of the containing byte
    "BYTE": DataType.BYTE,
    "SINT": DataType.SINT,
    "USINT": DataType.USINT,
    "INT": DataType.INT,
    "UINT": DataType.UINT,
    "WORD": DataType.WORD,
    "DINT": DataType.DINT,
    "UDINT": DataType.UDINT,
    "DWORD": DataType.DWORD,
    "REAL": DataType.REAL,
    "LINT": DataType.LINT,
    "ULINT": DataType.ULINT,
    "LWORD": DataType.LWORD,
    "LREAL": DataType.LREAL,
}


# Errors that mean the connection is gone or can no longer be trusted. A stale
# or lost packet is a protocol error in both libraries, but it leaves the
# stream out of step, so it counts. Anything else a read or write raises is
# about the item that was asked for.
_CONNECTION_ERRORS: tuple[type[BaseException], ...] = (
    OSError,
    legacy_error.S7ConnectionError,
    legacy_error.S7TimeoutError,
    legacy_error.S7AuthenticationError,
    legacy_error.S7StalePacketError,
    legacy_error.S7PacketLostError,
    commplus_error.S7ConnectionError,
    commplus_error.S7TimeoutError,
    commplus_error.S7AuthenticationError,
    commplus_error.S7IntegrityError,
    commplus_error.S7StalePacketError,
    commplus_error.S7PacketLostError,
)


def is_connection_error(err: BaseException) -> bool:
    """Whether ``err`` is about the connection rather than about one tag."""
    return isinstance(err, _CONNECTION_ERRORS)


_TIMEOUT_ERRORS: tuple[type[BaseException], ...] = (
    TimeoutError,
    legacy_error.S7TimeoutError,
    commplus_error.S7TimeoutError,
)


def is_timeout_error(err: BaseException) -> bool:
    """Whether ``err`` means the PLC did not answer in time."""
    return isinstance(err, _TIMEOUT_ERRORS)


_AUTHENTICATION_ERRORS: tuple[type[BaseException], ...] = (
    legacy_error.S7AuthenticationError,
    commplus_error.S7AuthenticationError,
)


def is_authentication_error(err: BaseException) -> bool:
    """Whether ``err`` means the PLC refused the password."""
    return isinstance(err, _AUTHENTICATION_ERRORS)


def is_certificate_error(err: BaseException) -> bool:
    """Whether ``err`` means the PLC presented another certificate than the pinned one."""
    return isinstance(err, commplus_error.S7CertificateError)


# What each library calls the operating states the sensor reports. Anything
# else (python-snap7's "S7CpuStatusUnknown", s7commplus's "UNKNOWN") is None.
_LEGACY_CPU_STATES = {"S7CpuStatusRun": CPU_STATE_RUN, "S7CpuStatusStop": CPU_STATE_STOP}
_COMMPLUS_CPU_STATES = {"RUN": CPU_STATE_RUN, "STOP": CPU_STATE_STOP}


class TagReadError(Exception):
    """Stands in for the value of a tag the PLC could not read."""


class PlcClient(Protocol):
    """What the coordinator needs from a PLC connection."""

    @property
    def connected(self) -> bool: ...

    def connect(self) -> None: ...

    def disconnect(self) -> None: ...

    def read_tags(self, tags: list[Tag]) -> list[Any]:
        """Read all tags; raise if any of them cannot be read."""
        ...

    def read_each(self, tags: list[Tag]) -> list[Any]:
        """Read all tags, with a ``TagReadError`` in place of each unreadable one.

        Raises only for connection errors.
        """
        ...

    def write_tag(self, tag: Tag, value: Any) -> None: ...

    def get_cpu_state(self) -> str | None:
        """The CPU's operating state, ``"run"`` or ``"stop"``, or None if the PLC does not say."""
        ...


def _reject_symbolic(tag: Tag) -> None:
    if tag.is_symbolic:
        raise NotImplementedError(f"Symbolic (LID-based) access is not supported: {tag}")


class LegacyPlcClient:
    """Classic S7 backend (python-snap7)."""

    def __init__(self, host: str, rack: int, slot: int, port: int) -> None:
        self._client = LegacyClient()
        self._host = host
        self._rack = rack
        self._slot = slot
        self._port = port

    @property
    def connected(self) -> bool:
        return bool(self._client.connected)

    def connect(self) -> None:
        self._client.connect(self._host, self._rack, self._slot, self._port)

    def disconnect(self) -> None:
        self._client.disconnect()

    def read_tags(self, tags: list[Tag]) -> list[Any]:
        # Passing Tag objects lets python-snap7's optimizer coalesce reads.
        # python-snap7 refuses more than MAX_VARS tags per call, so longer
        # lists go out in groups.
        step = self._client.MAX_VARS
        values: list[Any] = []
        for start in range(0, len(tags), step):
            values.extend(self._client.read_tags(tags[start : start + step]))
        return values

    def read_each(self, tags: list[Tag]) -> list[Any]:
        # The PLC refuses a whole request over one bad item, so a group that
        # fails is read again tag by tag to find which ones are readable.
        step = self._client.MAX_VARS
        values: list[Any] = []
        for start in range(0, len(tags), step):
            group = tags[start : start + step]
            try:
                values.extend(self._client.read_tags(group))
            except Exception as err:
                if is_connection_error(err):
                    raise
                values.extend(self._read_one(tag) for tag in group)
        return values

    def _read_one(self, tag: Tag) -> Any:
        try:
            return self._client.read_tags([tag])[0]
        except Exception as err:
            if is_connection_error(err):
                raise
            return TagReadError(str(err))

    def write_tag(self, tag: Tag, value: Any) -> None:
        self._client.write_tag(tag, value)

    def get_cpu_state(self) -> str | None:
        # Reads SZL 0x0424; python-snap7 before 3.5.0 always answered "run".
        return _LEGACY_CPU_STATES.get(self._client.get_cpu_state())


class CommPlusPlcClient:
    """S7CommPlus backend (s7commplus) for S7-1200/1500."""

    def __init__(
        self,
        host: str,
        port: int,
        use_tls: bool,
        password: str | None,
        username: str | None = None,
        certificate_fingerprint: str | None = None,
    ) -> None:
        self._client = CommPlusClient()
        self._host = host
        self._port = port
        self._password = password
        self._username = username
        self._tls_options: dict[str, Any] = {"use_tls": use_tls}
        self._warn_unchecked = False
        if use_tls and certificate_fingerprint:
            self._tls_options["tls_cert_fingerprint"] = certificate_fingerprint
        elif use_tls:
            self._warn_unchecked = True
            # s7commplus after 0.11.0 refuses TLS without a way to check the
            # certificate, unless told to; older releases do not know the option.
            if "tls_allow_untrusted" in inspect.signature(self._client.connect).parameters:
                self._tls_options["tls_allow_untrusted"] = True

    @property
    def connected(self) -> bool:
        return bool(self._client.connected)

    def connect(self) -> None:
        self._connect()
        if self._warn_unchecked:
            self._warn_unchecked = False  # once, not on every reconnect
            fingerprint = self._client.peer_certificate_fingerprint()
            _LOGGER.warning(
                "The certificate of the PLC at %s is not checked. To accept only this PLC, enter its SHA-256 "
                "fingerprint with Reconfigure: %s",
                self._host,
                fingerprint.hex() if fingerprint else "unknown",
            )

    def _connect(self) -> None:
        if not self._username:
            self._client.connect(self._host, self._port, password=self._password or None, **self._tls_options)
            return
        # s7commplus takes a user name only through authenticate(). Given to
        # connect(), the password would first be tried without the user name,
        # which a PLC with user management (UMAC) refuses.
        self._client.connect(self._host, self._port, **self._tls_options)
        try:
            self._client.authenticate(self._password or "", self._username)
        except BaseException:
            self._client.disconnect()
            raise

    def disconnect(self) -> None:
        self._client.disconnect()

    def _read_raw(self, tag: Tag) -> bytes:
        if tag.area == Area.DB:
            data = self._client.db_read(tag.db_number, tag.byte_offset, tag.size)
        else:
            data = self._client.read_area(_AREA_RIDS[Area(tag.area)], tag.byte_offset, tag.size)
        if len(data) < tag.size:
            raise RuntimeError(f"Short read for {tag}: got {len(data)} of {tag.size} bytes")
        return data

    def read_tags(self, tags: list[Tag]) -> list[Any]:
        for tag in tags:
            _reject_symbolic(tag)
        db_idx = [i for i, t in enumerate(tags) if t.area == Area.DB]
        results: list[Any] = [None] * len(tags)

        # All DB tags go out in one request; other areas are read one by one.
        if db_idx:
            chunks = self._client.db_read_multi([(tags[i].db_number, tags[i].byte_offset, tags[i].size) for i in db_idx])
            for i, chunk in zip(db_idx, chunks, strict=True):
                if len(chunk) < tags[i].size:
                    raise RuntimeError(f"Read failed for {tags[i]}")
                results[i] = decode_tag(tags[i], bytearray(chunk))
        for i, tag in enumerate(tags):
            if tag.area != Area.DB:
                results[i] = decode_tag(tag, bytearray(self._read_raw(tag)))
        return results

    def read_each(self, tags: list[Tag]) -> list[Any]:
        for tag in tags:
            _reject_symbolic(tag)
        db_idx = [i for i, t in enumerate(tags) if t.area == Area.DB]
        results: list[Any] = [None] * len(tags)

        if db_idx:
            chunks = self._client.db_read_multi([(tags[i].db_number, tags[i].byte_offset, tags[i].size) for i in db_idx])
            # An unreadable item comes back empty, and so does every item of a
            # request the PLC refused as a whole. If nothing came back, ask
            # again tag by tag before giving up on all of them.
            refused = len(db_idx) > 1 and not any(chunks)
            for i, chunk in zip(db_idx, chunks, strict=True):
                if refused:
                    results[i] = self._read_one(tags[i])
                elif len(chunk) < tags[i].size:
                    results[i] = TagReadError(f"Read failed for {tags[i]}")
                else:
                    results[i] = decode_tag(tags[i], bytearray(chunk))
        for i, tag in enumerate(tags):
            if tag.area != Area.DB:
                results[i] = self._read_one(tag)
        return results

    def _read_one(self, tag: Tag) -> Any:
        try:
            return decode_tag(tag, bytearray(self._read_raw(tag)))
        except Exception as err:
            if is_connection_error(err):
                raise
            return TagReadError(str(err))

    def write_tag(self, tag: Tag, value: Any) -> None:
        _reject_symbolic(tag)
        buf = bytearray(tag.size)
        if tag.datatype.upper() == "BOOL":
            buf[:] = self._read_raw(tag)[: tag.size]
        encode_tag(tag, buf, value)
        datatype = _WRITE_DATATYPES.get(tag.datatype.upper(), DataType.BLOB)
        if tag.area == Area.DB:
            self._client.db_write(tag.db_number, tag.byte_offset, bytes(buf), datatype)
        else:
            self._client.write_area(_AREA_RIDS[Area(tag.area)], tag.byte_offset, bytes(buf), datatype=datatype)

    def get_cpu_state(self) -> str | None:
        return _COMMPLUS_CPU_STATES.get(self._client.get_cpu_state())


def create_client(
    protocol: str,
    *,
    host: str,
    rack: int,
    slot: int,
    port: int,
    use_tls: bool,
    password: str | None,
    username: str | None = None,
    certificate_fingerprint: str | None = None,
) -> PlcClient:
    """Build the backend for the configured protocol."""
    if protocol == PROTOCOL_S7COMMPLUS:
        return CommPlusPlcClient(host, port, use_tls, password, username, certificate_fingerprint)
    if protocol == PROTOCOL_LEGACY:
        return LegacyPlcClient(host, rack, slot, port)
    raise ValueError(f"Unknown protocol: {protocol!r}")
