"""A user name logs in to a PLC with user management (UMAC).

s7commplus takes a user name only through ``authenticate()``, after the
session is open. The emulator has no user management and no legitimation, so
these tests run the real client against it and record what reaches
``authenticate()``: the call the PLC would answer.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry
from s7commplus import Client as CommPlusClient
from s7commplus import error as commplus_error

from custom_components.s7 import config_flow
from custom_components.s7.config_flow import username_error
from custom_components.s7.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_PROTOCOL,
    CONF_TAGS,
    CONF_USE_TLS,
    CONF_USERNAME,
    DOMAIN,
    plc_id,
)
from custom_components.s7.plc import create_client


def _record_authenticate(monkeypatch: pytest.MonkeyPatch, error: Exception | None = None) -> list[tuple[str, str]]:
    """Record every ``authenticate()`` call, raising ``error`` if given."""
    calls: list[tuple[str, str]] = []

    def authenticate(self: CommPlusClient, password: str, username: str = "") -> None:
        calls.append((password, username))
        if error is not None:
            raise error

    monkeypatch.setattr(CommPlusClient, "authenticate", authenticate)
    return calls


def _client(port: int, **kwargs: Any) -> Any:
    options: dict[str, Any] = {"host": "127.0.0.1", "rack": 0, "slot": 1, "port": port, "use_tls": False}
    return create_client("s7commplus", **(options | kwargs))


def _commplus_data(port: int, **data: Any) -> dict[str, Any]:
    return {
        CONF_HOST: "127.0.0.1",
        CONF_PORT: port,
        CONF_PROTOCOL: "s7commplus",
        CONF_USE_TLS: True,
        CONF_USERNAME: "operator",
        CONF_PASSWORD: "secret",
        CONF_TAGS: "DB1.DBW4:INT",
    } | data


def test_a_user_name_is_sent_with_the_password(s7commplus_server, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _record_authenticate(monkeypatch)
    client = _client(s7commplus_server[1], password="secret", username="operator")
    client.connect()
    try:
        assert calls == [("secret", "operator")]
        assert client.connected
    finally:
        client.disconnect()


def test_without_a_user_name_the_password_goes_to_connect(s7commplus_server, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _record_authenticate(monkeypatch)
    client = _client(s7commplus_server[1], password="secret")
    client.connect()
    try:
        assert calls == []  # connect() legitimates by itself, over TLS only
    finally:
        client.disconnect()


def test_a_refused_login_closes_the_session(s7commplus_server, monkeypatch: pytest.MonkeyPatch) -> None:
    _record_authenticate(monkeypatch, commplus_error.S7AuthenticationError("refused"))
    client = _client(s7commplus_server[1], password="wrong", username="operator")
    with pytest.raises(commplus_error.S7AuthenticationError):
        client.connect()
    assert not client.connected


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({CONF_PROTOCOL: "s7commplus", CONF_USE_TLS: True, CONF_USERNAME: "operator"}, None),
        ({CONF_PROTOCOL: "s7commplus", CONF_USE_TLS: False, CONF_USERNAME: "operator"}, "username_needs_tls"),
        ({CONF_PROTOCOL: "legacy", CONF_USE_TLS: True, CONF_USERNAME: "operator"}, "username_needs_tls"),
        ({CONF_USE_TLS: True, CONF_USERNAME: "operator"}, "username_needs_tls"),  # legacy by default
        ({CONF_PROTOCOL: "legacy", CONF_USERNAME: ""}, None),
        ({CONF_PROTOCOL: "legacy"}, None),
    ],
)
def test_a_user_name_needs_s7commplus_with_tls(data: dict[str, Any], expected: str | None) -> None:
    assert username_error(data) == expected


async def test_user_flow_refuses_a_user_name_without_tls(hass: HomeAssistant, s7commplus_server, monkeypatch) -> None:
    calls = _record_authenticate(monkeypatch)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], _commplus_data(s7commplus_server[1], **{CONF_USE_TLS: False})
    )
    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {"base": "username_needs_tls"}
    assert calls == []  # refused before any connection
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_user_flow_reports_a_refused_login(hass: HomeAssistant, s7commplus_server, monkeypatch) -> None:
    _record_authenticate(monkeypatch, commplus_error.S7AuthenticationError("refused"))
    # The emulator has no TLS: the form asks for it, so the user name check
    # passes, and the test connection then runs without it.
    create_client = config_flow.create_client

    def plain_client(*args: Any, **kwargs: Any) -> Any:
        return create_client(*args, **(kwargs | {"use_tls": False}))

    monkeypatch.setattr(config_flow, "create_client", plain_client)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], _commplus_data(s7commplus_server[1]))
    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


async def test_entry_logs_in_with_the_user_name(hass: HomeAssistant, s7commplus_server, monkeypatch) -> None:
    calls = _record_authenticate(monkeypatch)
    data = _commplus_data(s7commplus_server[1], **{CONF_USE_TLS: False, CONF_TAGS: ["DB1.DBW4:INT"]})
    entry = MockConfigEntry(domain=DOMAIN, title="S7 127.0.0.1", data=data, unique_id=plc_id(data), minor_version=2)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert ("secret", "operator") in calls
    await hass.config_entries.async_unload(entry.entry_id)
