"""The PLC's TLS certificate: pinned when a fingerprint is set, accepted with a warning otherwise."""

from __future__ import annotations

import datetime
import ipaddress
import logging
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry
from s7commplus import Client as CommPlusClient
from s7commplus.protocol import ProtocolVersion
from s7commplus.server import S7CommPlusServer

from custom_components.s7.config_flow import fingerprint_error
from custom_components.s7.const import (
    CONF_CERTIFICATE_FINGERPRINT,
    CONF_HOST,
    CONF_PORT,
    CONF_PROTOCOL,
    CONF_TAGS,
    CONF_USE_TLS,
    DOMAIN,
    plc_id,
)
from custom_components.s7.plc import create_client


@pytest.fixture
def tls_server(tmp_path: Path) -> Generator[tuple[int, str]]:
    """An S7CommPlus emulator with TLS: its port and its certificate's fingerprint."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "PLC")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    server = S7CommPlusServer(protocol_version=ProtocolVersion.V2)
    server.register_raw_db(1, bytearray(b"\x00\x00\x00\x00\x00\x2a" + bytes(94)))
    server.start(host="127.0.0.1", port=0, use_tls=True, tls_cert=str(cert_path), tls_key=str(key_path))
    yield server.port, certificate.fingerprint(hashes.SHA256()).hex(":")
    server.stop()


def _client(port: int, fingerprint: str | None = None) -> Any:
    return create_client(
        "s7commplus",
        host="127.0.0.1",
        rack=0,
        slot=1,
        port=port,
        use_tls=True,
        password=None,
        certificate_fingerprint=fingerprint,
    )


def _data(port: int, **data: Any) -> dict[str, Any]:
    return {
        CONF_HOST: "127.0.0.1",
        CONF_PORT: port,
        CONF_PROTOCOL: "s7commplus",
        CONF_USE_TLS: True,
        CONF_TAGS: "DB1.DBW4:INT",
    } | data


def test_without_a_fingerprint_the_log_shows_the_one_to_enter(tls_server, caplog: pytest.LogCaptureFixture) -> None:
    port, fingerprint = tls_server
    client = _client(port)
    with caplog.at_level(logging.WARNING, logger="custom_components.s7"):
        for _ in range(2):  # a reconnect does not repeat the warning
            client.connect()
            client.disconnect()
    messages = [r.getMessage() for r in caplog.records if r.name == "custom_components.s7.plc"]
    assert len(messages) == 1
    assert fingerprint.replace(":", "") in messages[0]


@pytest.mark.parametrize("fingerprint", [None, "ab" * 32])
def test_the_library_is_told_how_to_check_the_certificate(monkeypatch: pytest.MonkeyPatch, fingerprint: str | None) -> None:
    """The s7commplus release after 0.11.0 refuses TLS that names neither a pin nor tls_allow_untrusted."""
    seen: dict[str, Any] = {}

    def connect(self, host, port=102, *, use_tls=False, password=None, tls_cert_fingerprint=None, tls_allow_untrusted=False):
        seen.update(pin=tls_cert_fingerprint, allow=tls_allow_untrusted)

    monkeypatch.setattr(CommPlusClient, "connect", connect)
    _client(102, fingerprint).connect()
    assert seen == {"pin": fingerprint, "allow": fingerprint is None}


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({}, None),
        ({CONF_CERTIFICATE_FINGERPRINT: ""}, None),
        ({CONF_CERTIFICATE_FINGERPRINT: "AB:" * 31 + "AB"}, None),
        ({CONF_CERTIFICATE_FINGERPRINT: "sha256 Fingerprint=" + "AB:" * 31 + "AB"}, None),
        ({CONF_CERTIFICATE_FINGERPRINT: "AB:CD"}, "invalid_fingerprint"),
        ({CONF_CERTIFICATE_FINGERPRINT: "ab" * 32, CONF_USE_TLS: False}, "fingerprint_needs_tls"),
        ({CONF_CERTIFICATE_FINGERPRINT: "ab" * 32, CONF_PROTOCOL: "legacy"}, "fingerprint_needs_tls"),
    ],
)
def test_fingerprint_error(data: dict[str, Any], expected: str | None) -> None:
    assert fingerprint_error(_data(102, **data)) == expected


async def test_user_flow_checks_the_fingerprint(hass: HomeAssistant, tls_server) -> None:
    port, fingerprint = tls_server
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], _data(port, **{CONF_CERTIFICATE_FINGERPRINT: "00" * 32})
    )
    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {"base": "wrong_certificate"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], _data(port, **{CONF_CERTIFICATE_FINGERPRINT: fingerprint})
    )
    await hass.async_block_till_done()
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["result"].state is ConfigEntryState.LOADED
    await hass.config_entries.async_unload(result["result"].entry_id)


async def test_an_entry_from_before_the_fingerprint_still_loads(hass: HomeAssistant, tls_server) -> None:
    data = _data(tls_server[0], **{CONF_TAGS: ["DB1.DBW4:INT"]})
    entry = MockConfigEntry(domain=DOMAIN, title="S7 127.0.0.1", data=data, unique_id=plc_id(data), minor_version=2)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.data["DB1.DBW4:INT"] == 42
    await hass.config_entries.async_unload(entry.entry_id)
