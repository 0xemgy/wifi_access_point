"""Integration tests: wap-helper + LinuxBackend + real hostapd on mac80211_hwsim radios.

Verification level: "hwsim (simulated kernel radio)". These tests exercise the Linux kernel's
WiFi stack (cfg80211/mac80211), real hostapd and a real WiFi client (wpa_supplicant), but not
real drivers, firmware, radio behaviour or a Proxmox LXC container.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import NETNS, sh

from wap.backends.linux import LinuxBackend
from wap.core.models import DesiredBss, DesiredRadio, DesiredState, RadioCapabilities, usable_channels
from wap.helper.parsers import parse_iw_dev
from wap.settings import Settings

PASSPHRASE = "hwsim-test-passphrase"  # noqa: S105 - test network in a simulated radio


def wait_for(condition: Callable[[], Any], timeout: float = 30.0, what: str = "condition") -> Any:
    deadline = time.time() + timeout
    while True:
        value = condition()
        if value:
            return value
        if time.time() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(0.5)


@pytest.fixture(scope="module")
def backend(lab: dict[str, Any], tmp_path_factory: pytest.TempPathFactory) -> LinuxBackend:
    settings = Settings(mode="linux", data_dir=tmp_path_factory.mktemp("web"), helper_socket=lab["socket"])
    return LinuxBackend(settings)


@pytest.fixture(scope="module")
def radios(backend: LinuxBackend) -> list[RadioCapabilities]:
    caps = sorted(backend.capabilities(), key=lambda c: c.phy)
    assert len(caps) >= 2, caps
    return caps


def links() -> dict[str, dict[str, Any]]:
    return {d["ifname"]: d for d in json.loads(sh("ip", "-j", "addr", "show"))}


def addresses(link: dict[str, Any]) -> list[str]:
    return [f"{a['local']}/{a['prefixlen']}" for a in link.get("addr_info", []) if a.get("scope") == "global"]


def bss(ssid: str, uplink: str, security: str = "wpa2") -> DesiredBss:
    return DesiredBss(f"id-{ssid}", ssid, security, PASSPHRASE, uplink)  # type: ignore[arg-type]


def radio(
    cap: RadioCapabilities,
    ifname: str,
    *networks: DesiredBss,
    channel: int = 1,
    band: str = "2g",
    enabled: bool = True,
) -> DesiredRadio:
    return DesiredRadio(cap.id, ifname, enabled, band, channel, 20, None, tuple(networks))  # type: ignore[arg-type]


# --------------------------------------------------------------------------- WiFi client (netns "wapsta")


def client_ifname() -> str:
    out = sh("ip", "netns", "exec", NETNS, "iw", "dev")
    return next(line.split()[1] for line in out.splitlines() if line.strip().startswith("Interface"))


def connect_client(work: Path, ssid: str, security: str, freq: int) -> str:
    """Start wpa_supplicant in the client namespace; return the client's MAC address."""
    ifname = client_ifname()
    disconnect_client(work)
    key = (
        f'key_mgmt=SAE\n  sae_password="{PASSPHRASE}"\n  ieee80211w=2'
        if security == "sae"
        else f'key_mgmt=WPA-PSK\n  psk="{PASSPHRASE}"'
    )
    conf = work / f"wpa-{ssid}.conf"
    conf.write_text(
        f'ctrl_interface=/run/wpa-wapsta\nnetwork={{\n  ssid="{ssid}"\n  {key}\n  scan_freq={freq}\n}}\n'
    )
    sh("ip", "netns", "exec", NETNS, "ip", "link", "set", "dev", ifname, "up")
    sh(
        "ip",
        "netns",
        "exec",
        NETNS,
        "wpa_supplicant",
        "-B",
        "-D",
        "nl80211",
        "-i",
        ifname,
        "-c",
        str(conf),
        "-f",
        str(work / f"wpa-{ssid}.log"),
        "-P",
        str(work / "wpa-wapsta.pid"),
    )
    return sh("ip", "netns", "exec", NETNS, "cat", f"/sys/class/net/{ifname}/address").strip()


def disconnect_client(work: Path) -> None:
    sh("pkill", "-F", str(work / "wpa-wapsta.pid"), check=False)
    time.sleep(0.5)


# --------------------------------------------------------------------------- tests (run in order)


def test_detects_hwsim_radios(radios: list[RadioCapabilities]) -> None:
    for cap in radios[:2]:
        assert cap.model == "mac80211_hwsim (simulated radio)"
        assert cap.ap_supported and cap.max_ap_interfaces >= 2
        assert [b.band for b in cap.bands if b.band != "6g"] == ["2g", "5g"]  # 6 GHz depends on the kernel
        assert cap.wpa3_supported and cap.tx_power_settable


def test_uplinks_and_regulatory(backend: LinuxBackend) -> None:
    ups = {u.name: u for u in backend.uplinks()}
    assert {"wapup1", "wapup2"} <= set(ups)
    assert ups["wapup2"].addresses == ("10.99.2.1/24",)
    assert not ups["wapup1"].is_management
    assert any(u.is_management for u in ups.values())  # the runner's own default route
    reported = sh("iw", "reg", "get").split("country ", 1)[1][:2]
    assert backend.regulatory().country == reported
    assert backend.system_info().hostapd_version not in ("unknown", "not installed")


def card_ifname(cap: RadioCapabilities, default: str) -> str:
    """The interface the card already has: the helper uses it as it is and never renames it."""
    index = int(cap.phy.removeprefix("phy"))
    names = [d.name for d in parse_iw_dev(sh("iw", "dev")) if d.phy_index == index]
    return names[0] if names else default


def test_multi_ssid_with_bridges_and_wpa2_client(
    backend: LinuxBackend, radios: list[RadioCapabilities], lab: dict[str, Any]
) -> None:
    base = card_ifname(radios[0], "wap0")
    desired = DesiredState(
        (
            radio(
                radios[0],
                "wap0",
                bss("wap-ci-home", "wapup1"),
                bss("wap-ci-iot", "wapup2", "wpa2_wpa3"),
                channel=1,
            ),
        ),
        "DE",
    )
    backend.apply(desired)
    rt = {r.radio_id: r for r in backend.runtime()}[radios[0].id]
    assert rt.state == "active" and rt.channel == 1
    assert [b.ifname for b in rt.bss] == [base, "wap0_1"]
    assert all(b.bssid for b in rt.bss) and rt.bss[0].bssid != rt.bss[1].bssid

    ln = links()
    assert ln[base]["master"] == "br-wapup1" and ln["wapup1"]["master"] == "br-wapup1"
    assert ln["wap0_1"]["master"] == "br-wapup2" and ln["wapup2"]["master"] == "br-wapup2"
    # risk R4: the uplink's address and route moved to the bridge
    assert addresses(ln["br-wapup2"]) == ["10.99.2.1/24"] and addresses(ln["wapup2"]) == []
    assert "10.98.0.0/16" in sh("ip", "route", "show", "dev", "br-wapup2")
    assert ln["br-wapup2"]["address"] == ln["wapup2"]["address"]
    conf = Path(lab["work"]) / "run" / "conf" / "wap0.conf"
    assert oct(conf.stat().st_mode & 0o777) == "0o600"

    mac = connect_client(Path(lab["work"]), "wap-ci-home", "wpa2", 2412)
    stations = wait_for(
        lambda: [s for s in backend.stations() if s.mac == mac], what="WPA2 client association"
    )
    assert stations[0].ifname == base
    disconnect_client(Path(lab["work"]))


def test_wpa3_sae_client_on_second_ssid(backend: LinuxBackend, lab: dict[str, Any]) -> None:
    mac = connect_client(Path(lab["work"]), "wap-ci-iot", "sae", 2412)
    stations = wait_for(
        lambda: [s for s in backend.stations() if s.mac == mac], what="SAE client association"
    )
    assert stations[0].ifname == "wap0_1"
    disconnect_client(Path(lab["work"]))


def test_watchdog_restarts_crashed_hostapd(backend: LinuxBackend, radios: list[RadioCapabilities]) -> None:
    svc = next(s for s in backend.services() if radios[0].id in s.name)
    old_pid = svc.detail.removeprefix("pid ")
    sh("kill", "-9", old_pid)

    def restarted() -> bool:
        s = next(s for s in backend.services() if radios[0].id in s.name)
        rt = {r.radio_id: r for r in backend.runtime()}[radios[0].id]
        return s.state == "running" and s.detail != f"pid {old_pid}" and rt.state == "active"

    wait_for(restarted, timeout=40, what="hostapd restart by the watchdog")


def test_second_radio_and_rollback(backend: LinuxBackend, radios: list[RadioCapabilities]) -> None:
    # 5 GHz needs a regulatory domain that allows AP mode there (DE on the runner); otherwise use 2.4 GHz.
    band, ch2 = ("5g", 36) if 36 in {c.number for c in usable_channels(radios[1], "5g")} else ("2g", 11)
    print(f"second radio: {band} channel {ch2}")
    first = DesiredState(
        (
            radio(radios[0], "wap0", bss("wap-ci-home", "wapup1"), channel=6),
            radio(radios[1], "wap1", bss("wap-ci-five", "wapup1"), band=band, channel=ch2),
        ),
        "DE",
    )
    backend.apply(first)
    rt = {r.radio_id: r for r in backend.runtime()}
    assert rt[radios[0].id].state == "active" and rt[radios[0].id].channel == 6
    assert rt[radios[1].id].state == "active" and rt[radios[1].id].channel == ch2
    assert "br-wapup2" not in links()  # no SSID on wapup2 any more: bridge removed ...
    assert addresses(links()["wapup2"]) == ["10.99.2.1/24"]  # ... and the address is back
    assert "10.98.0.0/16" in sh("ip", "route", "show", "dev", "wapup2")

    second = DesiredState((radio(radios[0], "wap0", bss("wap-ci-other", "wapup1"), channel=11),), "DE")
    backend.apply(second)
    assert {r.radio_id: r.state for r in backend.runtime()}[radios[1].id] == "off"
    backend.rollback()
    rt = {r.radio_id: r for r in backend.runtime()}
    assert rt[radios[0].id].channel == 6 and rt[radios[1].id].state == "active"
    assert [b.ssid for b in rt[radios[1].id].bss] == ["wap-ci-five"]


def test_validation_rejects_unsupported_settings(
    backend: LinuxBackend, radios: list[RadioCapabilities]
) -> None:
    from wap.backends.base import ApplyError

    bad = DesiredState(
        (radio(radios[0], "wap0", bss("x-ci", "wapup1"), channel=14),), "DE"
    )  # disabled channel
    with pytest.raises(ApplyError, match="Channel 14"):
        backend.apply(bad)
    assert {r.radio_id: r.state for r in backend.runtime()}[radios[0].id] == "active"  # unchanged


def test_automatic_channel_selection(backend: LinuxBackend, radios: list[RadioCapabilities]) -> None:
    if not radios[0].acs_supported:
        pytest.skip("ACS not detected for this radio")
    backend.apply(DesiredState((radio(radios[0], "wap0", bss("wap-ci-acs", "wapup1"), channel=0),), "DE"))
    rt = {r.radio_id: r for r in backend.runtime()}[radios[0].id]
    assert rt.state == "active" and rt.channel and 1 <= rt.channel <= 13


def test_everything_off(backend: LinuxBackend, radios: list[RadioCapabilities]) -> None:
    backend.apply(DesiredState((), "DE"))
    assert {r.state for r in backend.runtime()} == {"off"}
    ln = links()
    assert "br-wapup1" not in ln and "wap0_1" not in ln
    assert [s.name for s in backend.services()] == ["wap-helper"]


def test_passphrase_never_logged(lab: dict[str, Any]) -> None:
    log = Path(lab["log"]).read_text()
    assert "hostapd[" in log  # hostapd output is logged ...
    assert PASSPHRASE not in log  # ... but never the WiFi passphrase (DEBUG level)
