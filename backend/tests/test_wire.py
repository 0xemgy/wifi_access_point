"""Strict JSON codec shared by the web app and the helper."""

from __future__ import annotations

import json

import pytest

from tests.helper_fakes import fixture
from wap.core.models import (
    DesiredBss,
    DesiredRadio,
    DesiredState,
    RadioCapabilities,
    RadioRuntime,
    Regulatory,
)
from wap.core.wire import WireError, decode, encode
from wap.helper.parsers import parse_iw_list, phy_capabilities


def desired() -> DesiredState:
    bss = DesiredBss("n1", "Home", "wpa2", "passphrase1", "eth1", hidden=True)
    return DesiredState((DesiredRadio("02:00:00:00:00:00", "wap0", True, "2g", 6, 20, None, (bss,)),), "DE")


def roundtrip(tp, value):  # type: ignore[no-untyped-def]
    return decode(tp, json.loads(json.dumps(encode(value))))


def test_roundtrip_desired_state_and_capabilities() -> None:
    assert roundtrip(DesiredState, desired()) == desired()
    phy = parse_iw_list(fixture("iw_list_hwsim.txt"))[0]
    cap = phy_capabilities(phy, "02:00:00:00:00:00", "m", "d", True)
    assert roundtrip(RadioCapabilities, cap) == cap
    assert roundtrip(list[RadioRuntime], [RadioRuntime("x", "off")]) == [RadioRuntime("x", "off")]


def test_defaults_are_applied_for_missing_optional_fields() -> None:
    assert decode(Regulatory, {"country": "DE"}) == Regulatory("DE")


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda d: d.update(evil=1), "unknown field"),
        (lambda d: d["radios"][0].pop("ifname"), "ifname: value required"),
        (lambda d: d["radios"][0].update(channel="6"), "channel: integer expected"),
        (lambda d: d["radios"][0].update(channel=True), "channel: integer expected"),
        (lambda d: d["radios"][0].update(band="6g"), "band: unexpected value"),
        (lambda d: d["radios"][0]["networks"][0].update(security="wep"), "security: unexpected value"),
        (lambda d: d["radios"][0]["networks"][0].update(hidden="yes"), "hidden: boolean expected"),
        (lambda d: d["radios"][0].update(networks={"a": 1}), "networks: list expected"),
        (lambda d: d["radios"][0].update(tx_power_dbm=1.5), "tx_power_dbm"),
        (lambda d: d.update(radios=[None]), "object expected"),
    ],
)
def test_rejects_malformed_input(mutate, message) -> None:  # type: ignore[no-untyped-def]
    data = encode(desired())
    mutate(data)
    with pytest.raises(WireError, match=message):
        decode(DesiredState, data)


def test_optional_values_accept_null() -> None:
    data = encode(desired())
    data["country_code"] = None
    data["radios"][0]["tx_power_dbm"] = None
    state = decode(DesiredState, data)
    assert state.country_code is None and state.radios[0].tx_power_dbm is None
