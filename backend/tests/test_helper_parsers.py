"""Parsers for iw / ip / hostapd output (recorded-style fixtures in tests/fixtures/helper)."""

from __future__ import annotations

import json

import pytest

from tests.conftest import MOCK_DIR
from tests.helper_fakes import fixture
from wap.backends.mock.profile import load_profile
from wap.core.models import usable_channels
from wap.helper.parsers import (
    band_of,
    hostapd_version,
    parse_ip_addr,
    parse_ip_neigh,
    parse_ip_routes,
    parse_iw_dev,
    parse_iw_list,
    parse_iw_reg,
    parse_iw_reg_self_managed,
    parse_kv,
    parse_sta,
    phy_capabilities,
    survey_has_channel_time,
)


def caps(name: str, index: int = 0):  # type: ignore[no-untyped-def]
    phy = parse_iw_list(fixture(f"iw_list_{name}.txt"))[index]
    return phy, phy_capabilities(phy, "02:00:00:00:00:00", "model", "driver", acs=False)


def test_hwsim_two_phys_dual_band() -> None:
    phys = parse_iw_list(fixture("iw_list_hwsim.txt"))
    assert [(p.name, p.index) for p in phys] == [("phy0", 0), ("phy1", 1)]
    _, cap = caps("hwsim")
    assert cap.ap_supported
    assert cap.max_ap_interfaces == 16  # 2048 reported, capped
    assert cap.dfs_supported and cap.wpa3_supported and cap.tx_power_settable
    assert [b.band for b in cap.bands] == ["2g", "5g", "6g"]  # 6 GHz: shown, not configurable
    assert usable_channels(cap, "6g") == []
    g2, g5, _ = cap.bands
    assert g2.widths == (20, 40) and g2.standards == ("n", "ax")
    assert g5.widths == (20, 40, 80) and g5.standards == ("n", "ac", "ax")
    assert g2.channel(14) is not None and g2.channel(14).disabled  # type: ignore[union-attr]
    ch52 = g5.channel(52)
    assert ch52 is not None and ch52.radar and ch52.no_ir and ch52.freq_mhz == 5260
    assert g5.channel(149).no_ir and not g5.channel(149).radar  # type: ignore[union-attr]
    assert all(band_of(c.freq_mhz) == "5g" for c in g5.channels)  # 6 GHz entry dropped
    assert cap.tx_power_max_dbm == 26


def test_mediatek_older_iw_format() -> None:
    phy, cap = caps("mt7915")
    assert phy.name == "phy1"
    assert cap.max_ap_interfaces == 16
    assert [b.band for b in cap.bands] == ["5g"]
    band = cap.bands[0]
    assert band.widths == (20, 40, 80) and band.standards == ("n", "ac")
    assert [c.number for c in band.channels] == [
        36,
        40,
        44,
        48,
        52,
        56,
        60,
        64,
        149,
    ]  # DFS state lines skipped
    assert band.channel(36).max_power_dbm == 23.0  # type: ignore[union-attr]
    assert cap.dfs_supported and cap.wpa3_supported
    assert [c.number for c in usable_channels(cap, "5g")] == [36, 40, 44, 48, 52, 56, 60, 64]


def test_intel_like_card_is_limited() -> None:
    _, cap = caps("ax200")
    assert cap.ap_supported and cap.max_ap_interfaces == 1
    assert not cap.dfs_supported
    assert usable_channels(cap, "5g") == []  # every 5 GHz channel is no-IR
    assert [c.number for c in usable_channels(cap, "2g")] == [1, 6, 11]
    assert "Only one SSID (AP interface) is supported on this radio." in cap.limitations()


def test_real_ax210_matches_mock_profile() -> None:
    """Real `iw list` of an Intel AX210 (Proxmox VE 9.3.1); mail line wraps and indentation were restored."""
    _, cap = caps("ax210")
    assert cap.max_ap_interfaces == 1 and cap.wpa3_supported and not cap.dfs_supported
    assert [c.number for c in usable_channels(cap, "2g")] == list(range(1, 14))
    assert [c.number for c in usable_channels(cap, "5g")] == [149, 153, 157, 161, 165, 169, 173]
    six = cap.band("6g")
    assert six is not None and len([c for c in six.channels if not c.disabled]) == 24  # 5945-6425 MHz
    assert usable_channels(cap, "6g") == []  # shown, never configurable
    assert any("supports 6 GHz" in n and "no IR" in n for n in cap.limitations())

    sim = load_profile(MOCK_DIR / "intel-ax210.yaml").radios[0]
    same = ("phy", "ap_supported", "max_ap_interfaces", "acs_supported", "dfs_supported", "wpa3_supported")
    same += ("tx_power_settable", "tx_power_min_dbm", "tx_power_max_dbm", "bands")
    for name in same:
        assert getattr(sim, name) == getattr(cap, name), name


def test_card_without_ap_mode() -> None:
    phy, cap = caps("no_ap")
    assert not cap.ap_supported and cap.max_ap_interfaces == 0
    assert not cap.wpa3_supported and not cap.tx_power_settable


def test_iw_dev_skips_non_netdev_interfaces() -> None:
    devs = parse_iw_dev(fixture("iw_dev.txt"))
    assert [(d.phy_index, d.name, d.type) for d in devs] == [
        (1, "wlan1", "managed"),
        (0, "wap0_1", "AP"),
        (0, "wap0", "AP"),
    ]
    assert devs[2].addr == "02:00:00:00:00:00"


def test_survey_and_regulatory() -> None:
    assert survey_has_channel_time(fixture("iw_survey.txt"))
    assert not survey_has_channel_time("Survey data from wlan0\n\tfrequency: 2412 MHz\n\tnoise: -92 dBm\n")
    assert parse_iw_reg(fixture("iw_reg_get.txt")) == ("DE", "ETSI")  # global domain, not the phy's
    assert parse_iw_reg("country 00: DFS-UNSET\n\t(2402 - 2472 @ 40), (6, 20)\n") == ("00", "")
    assert parse_iw_reg("") == ("00", "")
    assert parse_iw_reg_self_managed(fixture("iw_reg_get.txt")) == {0: ("US", "FCC")}
    assert parse_iw_reg_self_managed("global\ncountry DE: DFS-ETSI\n\nphy#1\ncountry US: DFS-FCC\n") == {}


def test_ip_addr_json() -> None:
    text = json.dumps(
        [
            {
                "ifname": "lo",
                "flags": ["LOOPBACK", "UP"],
                "operstate": "UNKNOWN",
                "link_type": "loopback",
                "address": "00:00:00:00:00:00",
                "addr_info": [{"family": "inet", "local": "127.0.0.1", "prefixlen": 8, "scope": "host"}],
            },
            {
                "ifname": "eth0",
                "flags": ["BROADCAST", "UP", "LOWER_UP"],
                "operstate": "UP",
                "link_type": "ether",
                "address": "BC:24:11:AA:BB:CC",
                "master": "br-eth0",
                "linkinfo": {"info_kind": "veth"},
                "addr_info": [
                    {
                        "family": "inet",
                        "local": "192.168.1.50",
                        "prefixlen": 24,
                        "scope": "global",
                        "dynamic": True,
                    },
                    {"family": "inet6", "local": "fe80::1", "prefixlen": 64, "scope": "link"},
                ],
            },
            {
                "ifname": "eth1",
                "flags": ["BROADCAST"],
                "operstate": "DOWN",
                "link_type": "ether",
                "address": "bc:24:11:aa:bb:cd",
            },
        ]
    )
    lo, eth0, eth1 = parse_ip_addr(text)
    assert lo.link_type == "loopback" and lo.up
    assert eth0.kind == "veth" and eth0.master == "br-eth0" and eth0.mac == "bc:24:11:aa:bb:cc"
    assert [a.cidr for a in eth0.addresses] == ["192.168.1.50/24", "fe80::1/64"]
    assert eth0.addresses[0].dynamic and eth0.addresses[1].scope == "link"
    assert not eth1.up and eth1.kind == "" and eth1.addresses == ()
    assert parse_ip_addr("") == []
    with pytest.raises(ValueError):
        parse_ip_addr('{"not": "a list"}')


def test_ip_routes_and_neighbors() -> None:
    routes = parse_ip_routes(
        json.dumps(
            [
                {
                    "dst": "default",
                    "gateway": "192.168.1.1",
                    "dev": "eth0",
                    "protocol": "dhcp",
                    "metric": 100,
                },
                {"type": "broadcast", "dst": "192.168.1.255", "dev": "eth0"},
                {"dst": "192.168.1.0/24", "dev": "eth0", "protocol": "kernel", "scope": "link"},
            ]
        )
    )
    assert [(r.dst, r.gateway, r.protocol, r.metric) for r in routes] == [
        ("default", "192.168.1.1", "dhcp", 100),
        ("192.168.1.0/24", None, "kernel", None),
    ]
    neigh = parse_ip_neigh(
        json.dumps(
            [
                {"dst": "192.168.1.23", "dev": "br-eth0", "lladdr": "AA:BB:CC:00:00:01", "state": ["STALE"]},
                {"dst": "192.168.1.24", "dev": "br-eth0", "state": ["FAILED"]},
                {
                    "dst": "192.168.1.25",
                    "dev": "br-eth0",
                    "lladdr": "aa:bb:cc:00:00:02",
                    "state": ["INCOMPLETE"],
                },
            ]
        )
    )
    assert neigh == [("192.168.1.23", "aa:bb:cc:00:00:01", "br-eth0")]


def test_hostapd_control_replies() -> None:
    st = parse_kv("state=ENABLED\nphy=phy0\nfreq=2437\nchannel=6\nbss[0]=wap0\nbssid[0]=02:00:00:00:00:00\n")
    assert st["state"] == "ENABLED" and st["bss[0]"] == "wap0"
    sta = parse_sta("AA:BB:CC:DD:EE:FF\nflags=[AUTH][ASSOC][AUTHORIZED]\nconnected_time=42\nsignal=-51\n")
    assert sta == (
        "aa:bb:cc:dd:ee:ff",
        {"flags": "[AUTH][ASSOC][AUTHORIZED]", "connected_time": "42", "signal": "-51"},
    )
    assert parse_sta("") is None
    assert parse_sta("FAIL\n") is None
    assert hostapd_version("hostapd v2.11\nUser space daemon for IEEE 802.11 AP management") == "2.11"
    assert hostapd_version("") == "unknown"


def test_6ghz_is_never_configurable_even_with_free_channels() -> None:
    """This application does not write 6 GHz AP configurations, whatever the card reports."""
    from wap.core.models import BandCapabilities, Channel, RadioCapabilities

    free = BandCapabilities("6g", (Channel(1, 5955, 23.0),), (20,), ("ax",))
    cap = RadioCapabilities(
        id="02:00:00:00:00:01",
        phy="phy0",
        model="m",
        driver="d",
        ap_supported=True,
        max_ap_interfaces=1,
        bands=(free,),
    )
    assert usable_channels(cap, "6g") == []
    assert "this application cannot run an access point on 6 GHz yet" in " ".join(cap.limitations())
