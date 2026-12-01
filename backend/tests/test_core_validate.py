"""Validation of desired configurations against (simulated) hardware capabilities."""

from __future__ import annotations

from dataclasses import replace

import pytest

from wap.backends.mock import load_profile
from wap.core.models import DesiredBss, DesiredRadio, DesiredState
from wap.core.validate import (
    ht40_secondary,
    passphrase_problem,
    ssid_problem,
    validate_state,
    vht80_center,
)

from .conftest import MOCK_DIR, RADIO_A, RADIO_B

PROFILE = load_profile(MOCK_DIR / "default.yaml")


def bss(i: int = 0, **kw) -> DesiredBss:
    base = dict(network_id=f"n{i}", ssid=f"Net{i}", security="wpa2", passphrase="password123", uplink="eth1")
    return DesiredBss(**{**base, **kw})


def radio(radio_id: str = RADIO_A, networks: tuple = (), **kw) -> DesiredRadio:
    base = dict(
        radio_id=radio_id,
        ifname="wap0",
        enabled=True,
        band="2g",
        channel=6,
        width=20,
        tx_power_dbm=None,
        networks=networks or (bss(),),
    )
    return DesiredRadio(**{**base, **kw})


def check(*radios: DesiredRadio, country: str | None = "DE") -> set[str]:
    res = validate_state(DesiredState(radios=radios, country_code=country), PROFILE.radios, PROFILE.uplinks)
    return {i.code for i in res.errors}


def warnings(*radios: DesiredRadio) -> set[str]:
    res = validate_state(DesiredState(radios=radios, country_code="DE"), PROFILE.radios, PROFILE.uplinks)
    return {i.code for i in res.issues if i.severity == "warning"}


def test_valid_basic_config() -> None:
    assert check(radio()) == set()


@pytest.mark.parametrize(
    "ssid,ok",
    [
        ("a", True),
        ("x" * 32, True),
        ("x" * 33, False),
        ("", False),
        ("Café-Netz", True),
        ("ä" * 16, True),
        ("ä" * 17, False),
        ("bad\nssid", False),
        ("tab\t", False),
    ],
)
def test_ssid_rules(ssid: str, ok: bool) -> None:
    assert (ssid_problem(ssid) is None) is ok


@pytest.mark.parametrize(
    "pw,ok",
    [
        ("1234567", False),
        ("12345678", True),
        ("x" * 63, True),
        ("x" * 64, False),
        ("passwörter", False),
        ("pass word#1", True),
        ("line\nbreak1", False),
    ],
)
def test_passphrase_rules(pw: str, ok: bool) -> None:
    assert (passphrase_problem(pw) is None) is ok


def test_too_many_ssids_on_limited_radio() -> None:
    nets = (bss(0), bss(1))
    assert "too_many_ssids" in check(radio(RADIO_B, networks=nets))
    assert "too_many_ssids" not in check(radio(RADIO_A, networks=nets))


def test_eight_ssids_allowed_nine_not() -> None:
    assert check(radio(networks=tuple(bss(i) for i in range(8)))) == set()
    assert "too_many_ssids" in check(radio(networks=tuple(bss(i) for i in range(9))))


def test_limited_radio_has_no_5ghz_ap() -> None:
    assert "band_no_ap" in check(radio(RADIO_B, band="5g", channel=36))


def test_channel_rules() -> None:
    assert "channel_unavailable" in check(radio(channel=14))  # disabled in DE
    assert "channel_unavailable" in check(radio(band="5g", channel=149))
    assert check(radio(band="5g", channel=36)) == set()


def test_dfs_channel_needs_support_and_country() -> None:
    assert check(radio(band="5g", channel=100)) == set()
    assert "dfs_channel" in warnings(radio(band="5g", channel=100))
    assert "dfs_requires_country" in check(radio(band="5g", channel=100), country=None)


def test_acs_only_when_supported() -> None:
    assert check(radio(channel=0)) == set()
    assert "acs_unsupported" in check(radio(RADIO_B, channel=0))


def test_channel_width_rules() -> None:
    assert check(radio(band="5g", channel=36, width=80)) == set()
    assert check(radio(band="5g", channel=44, width=40)) == set()
    assert "width_unsupported" in check(radio(width=80))  # no 80 MHz on 2.4 GHz
    assert "width_unsupported" in check(radio(RADIO_B, width=40))
    # 80 MHz block 52-64 is DFS: fine on radio A (DFS supported)
    assert check(radio(band="5g", channel=52, width=80)) == set()


def test_ht40_and_vht_helpers() -> None:
    usable = set(range(1, 14))
    assert ht40_secondary("2g", 1, usable) == 1
    assert ht40_secondary("2g", 13, usable) == -1
    assert ht40_secondary("5g", 36, {36, 40}) == 1
    assert ht40_secondary("5g", 40, {36, 40}) == -1
    assert ht40_secondary("5g", 36, {36}) is None
    assert vht80_center(36) == 42
    assert vht80_center(100) == 106
    assert vht80_center(165) is None


def test_tx_power_rules() -> None:
    assert check(radio(tx_power_dbm=20)) == set()
    assert "tx_power_range" in check(radio(tx_power_dbm=21))  # 2.4 GHz channel limit is 20 dBm
    assert "tx_power_fixed" in check(radio(RADIO_B, tx_power_dbm=10))


def test_wpa3_requires_support() -> None:
    assert check(radio(networks=(bss(security="wpa3"),))) == set()
    assert "wpa3_unsupported" in check(radio(RADIO_B, networks=(bss(security="wpa2_wpa3"),)))


def test_uplink_rules() -> None:
    assert "uplink_missing" in check(radio(networks=(bss(uplink="eth9"),)))
    assert "uplink_management" in warnings(radio(networks=(bss(uplink="eth0"),)))


def test_duplicate_ssid_on_same_radio() -> None:
    assert "duplicate_ssid" in check(radio(networks=(bss(0, ssid="X"), bss(1, ssid="X"))))


def test_same_ssid_on_two_radios_is_fine() -> None:
    a = radio(networks=(bss(0, ssid="X"),))
    b = radio(RADIO_B, ifname="wap1", networks=(bss(1, ssid="X"),))
    assert check(a, b) == set()


def test_missing_radio_with_networks() -> None:
    assert "radio_missing" in check(radio("02:00:00:ff:ff:ff"))


def test_radio_without_ap_mode() -> None:
    p = load_profile(MOCK_DIR / "no-ap-support.yaml")
    state = DesiredState(radios=(radio(p.radios[0].id, networks=(bss(uplink="eth0"),)),))
    codes = {i.code for i in validate_state(state, p.radios, p.uplinks).errors}
    assert "ap_unsupported" in codes


def test_disabled_radio_only_warns() -> None:
    assert check(radio(enabled=False)) == set()
    assert "radio_disabled" in warnings(radio(enabled=False))


def test_duplicate_interface_names() -> None:
    assert "ifname_duplicate" in check(radio(), radio(RADIO_B))


def test_invalid_ifname_and_country() -> None:
    assert "ifname_invalid" in check(radio(ifname="bad name"))
    assert "country_invalid" in check(radio(), country="de")


def test_limitations_text() -> None:
    limited = next(r for r in PROFILE.radios if r.id == RADIO_B)
    text = " ".join(limited.limitations())
    assert "Only one SSID" in text and "WPA3 is not supported" in text
    assert "AP mode is not permitted on any 5 GHz channel" in text
    no_ap = replace(limited, ap_supported=False)
    assert no_ap.limitations() == ["This radio does not support access point (AP) mode."]
