"""HelperCore against a simulated Linux system (tests/helper_fakes.py)."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from tests.helper_fakes import Behaviour, FakeCtrl, FakeLauncher, FakeSystem
from wap.core.models import DesiredBss, DesiredRadio, DesiredState
from wap.core.wire import encode
from wap.helper import core as core_module
from wap.helper.core import HelperCore, HelperError, SysFS, model_name

RADIO_0 = "02:00:00:00:00:00"
RADIO_1 = "02:00:00:00:01:00"
PASS = "Very-Secret-42!"


class FakeSysFS(SysFS):
    def phy_mac(self, phy: str) -> str:
        return {"phy0": RADIO_0, "phy1": RADIO_1}.get(phy, "")

    def phy_driver(self, phy: str) -> str:
        return "mac80211_hwsim"

    def phy_uevent(self, phy: str) -> dict[str, str]:
        return {}

    def os_name(self) -> str:
        return "Alpine Linux v3.22"

    def uptime(self) -> int:
        return 123


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.system = FakeSystem()
        self.ctrl = FakeCtrl()
        self.launcher = FakeLauncher(self.system, self.ctrl)
        self.clock = Clock()
        self.core = HelperCore(
            self.system,
            self.launcher,
            self.ctrl,
            tmp_path / "run",
            FakeSysFS(),
            clock=self.clock,
            sleep=self.clock.sleep,
        )
        self.core.prepare_dirs()

    def links(self) -> dict[str, tuple[str | None, list[str]]]:
        return {n: (link.master, [a[1] for a in link.addrs]) for n, link in self.system.links.items()}


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def bss(ssid: str, uplink: str = "eth1", security: str = "wpa2", nid: str | None = None) -> DesiredBss:
    return DesiredBss(nid or f"net-{ssid}", ssid, security, PASS, uplink)  # type: ignore[arg-type]


def state(*radios: DesiredRadio, country: str | None = "DE") -> DesiredState:
    return DesiredState(tuple(radios), country)


def radio(
    *networks: DesiredBss,
    rid: str = RADIO_0,
    ifname: str = "wap0",
    channel: int = 6,
    band: str = "2g",
    tx: int | None = None,
    enabled: bool = True,
) -> DesiredRadio:
    return DesiredRadio(rid, ifname, enabled, band, channel, 20, tx, tuple(networks))  # type: ignore[arg-type]


# --------------------------------------------------------------------------- detection


def test_capabilities_from_iw_and_sysfs(env: Env) -> None:
    caps = env.core.capabilities()
    assert [c.id for c in caps] == [RADIO_0, RADIO_1]
    assert caps[0].phy == "phy0" and caps[0].model == "mac80211_hwsim (simulated radio)"
    assert caps[0].acs_supported  # survey dump reports channel times


def test_acs_not_offered_without_survey_data(env: Env) -> None:
    env.system.survey = False
    assert not env.core.capabilities()[0].acs_supported


def test_model_names() -> None:
    assert model_name("mt7915e", {"PCI_ID": "14C3:7915"}) == "mt7915e (PCI 14c3:7915)"
    assert model_name("mt7921u", {"PRODUCT": "e8d/7961/100"}) == "mt7921u (USB 0e8d:7961)"
    assert model_name("", {}) == "unknown driver"


def test_uplinks_exclude_wireless_and_loopback(env: Env) -> None:
    ups = {u.name: u for u in env.core.uplinks()}
    assert set(ups) == {"eth0", "eth1"}
    assert ups["eth0"].is_management and ups["eth0"].addresses == ("192.168.1.50/24",)
    assert not ups["eth1"].is_management and ups["eth1"].mac == "bc:24:11:00:00:02"


def test_regulatory_system_info_neighbors(env: Env) -> None:
    reg = env.core.regulatory()
    assert (reg.country, reg.dfs_region, reg.source) == ("DE", "ETSI", "host")
    assert "Proxmox host" in reg.note
    info = env.core.system_info()
    assert info.hostapd_version == "2.11" and info.os_name == "Alpine Linux v3.22" and not info.simulated
    assert [(n.ip, n.mac) for n in env.core.neighbors()] == [("192.168.1.23", "aa:bb:cc:00:00:01")]
    kinds = {i.name: i.kind for i in env.core.interfaces()}
    assert kinds == {
        "lo": "loopback",
        "eth0": "ethernet",
        "eth1": "ethernet",
        "wlan0": "wireless",
        "wlan1": "wireless",
    }


# --------------------------------------------------------------------------- apply


def test_apply_two_ssids_bridged_to_uplink(env: Env) -> None:
    env.core.apply(state(radio(bss("Home"), bss("IoT"))))

    links = env.links()
    assert "wap0" not in links and links["wlan0"][0] == "br-eth1"  # never renamed, bridged by hostapd
    assert links["wap0_1"][0] == "br-eth1"
    assert links["eth1"][0] == "br-eth1"
    assert env.system.links["br-eth1"].mac == "bc:24:11:00:00:02"  # bridge takes the uplink's MAC
    assert len(env.launcher.spawned) == 1
    conf = env.launcher.configs[0]
    assert "interface=wlan0" in conf and "bss=wap0_1" in conf and "country_code=DE" in conf
    conf_file = Path(env.launcher.spawned[0].argv[-1])
    assert conf_file.parent == env.core.conf_dir
    if sys.platform.startswith("linux"):
        assert conf_file.stat().st_mode & 0o777 == 0o600
    assert env.launcher.spawned[0].argv[0] == "/usr/sbin/hostapd"
    assert env.system.txpower == {"wlan0": "auto"}

    (rt0, rt1) = env.core.runtime()
    assert rt0.state == "active" and rt0.channel == 6
    assert [(b.ifname, b.ssid, b.bssid) for b in rt0.bss] == [
        ("wlan0", "Home", "02:00:00:00:00:00"),
        ("wap0_1", "IoT", "02:00:00:00:00:01"),
    ]
    assert rt1.state == "off"
    assert [s.state for s in env.core.services()] == ["running", "running"]
    saved = json.loads((env.core.run_dir / "state.json").read_text())
    applied = state(radio(bss("Home"), bss("IoT")))
    assert saved == encode(replace(applied, radios=(replace(applied.radios[0], base_ifname="wlan0"),)))


def test_unchanged_radio_is_not_restarted_and_tx_power_needs_no_restart(env: Env) -> None:
    env.core.apply(state(radio(bss("Home"))))
    env.core.apply(state(radio(bss("Home"))))
    assert len(env.launcher.spawned) == 1
    env.core.apply(state(radio(bss("Home"), tx=10)))
    assert len(env.launcher.spawned) == 1
    assert env.system.txpower["wlan0"] == "fixed 1000"


def test_changing_one_radio_leaves_the_other_running(env: Env) -> None:
    env.core.apply(
        state(radio(bss("Home")), radio(bss("Five"), rid=RADIO_1, ifname="wap1", band="5g", channel=36))
    )
    assert len(env.launcher.spawned) == 2
    first = env.launcher.spawned[0]
    env.core.apply(
        state(radio(bss("Home")), radio(bss("Five 2"), rid=RADIO_1, ifname="wap1", band="5g", channel=36))
    )
    assert len(env.launcher.spawned) == 3 and not first.terminated
    assert env.launcher.spawned[1].terminated


def test_validation_failure_changes_nothing(env: Env) -> None:
    with pytest.raises(HelperError) as exc:
        env.core.apply(state(radio(bss("Home"), channel=14)))  # channel 14 is disabled
    assert exc.value.code == "validation_failed"
    with pytest.raises(HelperError, match="SSID must not contain control characters"):
        env.core.apply(state(radio(bss("Evil\nctrl_interface=/tmp"))))
    assert env.system.changes() == [] and env.launcher.spawned == []


def test_leftover_bss_interfaces_are_removed(env: Env) -> None:
    from tests.helper_fakes import FakeLink

    env.system.links["wap0_3"] = FakeLink("wap0_3", "02:00:00:00:00:03", phy_index=0)
    env.core.apply(state(radio(bss("Home"))))
    assert "wap0_3" not in env.system.links
    assert ("iw", "dev", "wap0_3", "del") in env.system.calls


def test_new_interface_created_when_phy_has_none(env: Env) -> None:
    del env.system.links["wlan0"]
    env.core.apply(state(radio(bss("Home"))))
    assert ("iw", "phy", "phy0", "interface", "add", "wap0", "type", "managed") in env.system.calls


def test_disabling_radio_stops_hostapd_and_removes_bridge(env: Env) -> None:
    env.core.apply(state(radio(bss("Home"))))
    env.core.apply(state(radio(bss("Home"), enabled=False)))
    assert env.launcher.spawned[0].terminated
    assert "br-eth1" not in env.system.links and env.system.links["eth1"].master is None
    assert [r.state for r in env.core.runtime()] == ["off", "off"]


# --------------------------------------------------------------------------- management uplink (risk R4)


def test_bridging_management_uplink_moves_address_and_routes(env: Env) -> None:
    env.core.apply(state(radio(bss("Home", uplink="eth0"))))
    links = env.links()
    assert links["eth0"] == ("br-eth0", [])
    assert links["br-eth0"][1] == ["192.168.1.50/24"]
    assert {
        "dst": "default",
        "gateway": "192.168.1.1",
        "dev": "br-eth0",
        "protocol": "static",
    } in env.system.routes
    ups = {u.name: u for u in env.core.uplinks()}
    assert ups["eth0"].is_management and ups["eth0"].addresses == ("192.168.1.50/24",)

    env.core.apply(state(radio(bss("Home", uplink="eth1"))))  # move the SSID away again
    links = env.links()
    assert "br-eth0" not in links and links["eth0"] == (None, ["192.168.1.50/24"])
    assert any(r["dst"] == "default" and r["dev"] == "eth0" for r in env.system.routes)


def test_failed_port_attach_restores_uplink_address(env: Env) -> None:
    env.system.fail.add(("ip", "link", "set", "dev", "eth0", "master"))
    with pytest.raises(HelperError, match="bridge setup failed"):
        env.core.apply(state(radio(bss("Home", uplink="eth0"))))
    assert env.links()["eth0"] == (None, ["192.168.1.50/24"])
    assert any(r["dst"] == "default" and r["dev"] == "eth0" for r in env.system.routes)


# --------------------------------------------------------------------------- failures, rollback


def test_hostapd_failure_reports_output_and_rollback_restores_previous(env: Env) -> None:
    env.core.apply(state(radio(bss("Home"))))
    env.launcher.behaviours.append(
        Behaviour(
            exit_code=1, output=["Line 1", f"Invalid passphrase {PASS}", "wap0: interface state -> DISABLED"]
        )
    )
    with pytest.raises(HelperError) as exc:
        env.core.apply(state(radio(bss("Office"))))
    assert exc.value.code == "apply_failed"
    assert "hostapd exited with code 1" in exc.value.message
    assert PASS not in exc.value.message and "********" in exc.value.message  # passphrase masked

    env.core.rollback()
    assert "ssid2=" + b"Home".hex() in env.launcher.configs[-1]
    assert [r.state for r in env.core.runtime()][0] == "active"


def test_rollback_without_previous_state_turns_everything_off(env: Env) -> None:
    env.core.apply(state(radio(bss("Home"))))
    env.core.rollback()
    assert env.launcher.spawned[0].terminated
    assert [r.state for r in env.core.runtime()] == ["off", "off"]


def test_timeout_when_hostapd_never_becomes_ready(env: Env) -> None:
    env.launcher.behaviours.append(Behaviour(state="COUNTRY_UPDATE"))
    with pytest.raises(HelperError, match="did not become ready within 30 s"):
        env.core.apply(state(radio(bss("Home"))))
    assert env.launcher.spawned[0].terminated


def test_dfs_channel_counts_as_started(env: Env) -> None:
    env.launcher.behaviours.append(Behaviour(state="DFS"))
    env.core.apply(state(radio(bss("Five"), rid=RADIO_1, ifname="wap1", band="5g", channel=52)))
    rt = {r.radio_id: r for r in env.core.runtime()}
    assert rt[RADIO_1].state == "dfs_wait"


def test_country_code_fallback_for_unprivileged_containers(env: Env) -> None:
    env.launcher.behaviours.append(Behaviour(exit_code=1, output=["Failed to set country code"]))
    env.core.apply(state(radio(bss("Home"))))
    assert "country_code=DE" in env.launcher.configs[0]
    assert "country_code=" not in env.launcher.configs[1] and "ieee80211d" not in env.launcher.configs[1]
    rt = env.core.runtime()[0]
    assert rt.state == "active" and "regulatory domain of the Proxmox host" in rt.message
    env.core.apply(state(radio(bss("Home"))))  # still considered unchanged: no restart loop
    assert len(env.launcher.spawned) == 2


def test_country_code_fallback_impossible_on_dfs_channel(env: Env) -> None:
    env.launcher.behaviours.append(Behaviour(exit_code=1, output=["Failed to set country code"]))
    with pytest.raises(HelperError, match="DFS channels need it"):
        env.core.apply(state(radio(bss("Five"), rid=RADIO_1, ifname="wap1", band="5g", channel=52)))


def test_watchdog_restarts_then_gives_up(env: Env) -> None:
    env.core.apply(state(radio(bss("Home"))))
    for _ in range(3):
        env.launcher.spawned[-1].crash()
        env.core.watchdog()
    assert len(env.launcher.spawned) == 4
    env.launcher.spawned[-1].crash()
    env.core.watchdog()
    assert len(env.launcher.spawned) == 4
    rt = env.core.runtime()[0]
    assert rt.state == "failed" and "crashed repeatedly" in rt.message
    assert env.core.services()[1].state == "failed"
    env.core.apply(state(radio(bss("Home"))))  # a new apply starts it again
    assert env.core.runtime()[0].state == "active"


def test_missing_radio_is_reported(env: Env) -> None:
    env.core.apply(state(radio(bss("Home"))))
    env.system.iw_list = env.system.iw_list.split("Wiphy phy1")[0]  # phy1 vanished
    env.core._caps_cache = None
    other = radio(bss("Gone"), rid="02:00:00:00:09:00", ifname="wap9")
    env.core._current = state(radio(bss("Home")), other)
    rt = {r.radio_id: r.state for r in env.core.runtime()}
    assert rt == {RADIO_0: "active", "02:00:00:00:09:00": "missing"}


# --------------------------------------------------------------------------- clients, restore


def test_stations_from_control_interface(env: Env) -> None:
    env.core.apply(state(radio(bss("Home"), bss("IoT"))))
    env.ctrl.stations["wap0_1"] = [
        (
            "aa:bb:cc:00:00:01",
            {
                "flags": "[AUTH][ASSOC][AUTHORIZED]",
                "connected_time": "42",
                "signal": "-51",
                "rx_bytes": "100",
                "tx_bytes": "200",
            },
        ),
        ("aa:bb:cc:00:00:02", {"flags": "[AUTH]"}),  # not associated (yet)
    ]
    stations = env.core.stations()
    assert [(s.mac, s.ifname, s.connected_seconds, s.signal_dbm, s.rx_bytes) for s in stations] == [
        ("aa:bb:cc:00:00:01", "wap0_1", 42, -51, 100)
    ]


def test_restore_reapplies_saved_state(env: Env, tmp_path: Path) -> None:
    env.core.apply(state(radio(bss("Home"))))
    fresh = Env(tmp_path)  # same run dir: like a restarted helper
    fresh.core.restore()
    assert len(fresh.launcher.spawned) == 1 and fresh.core.runtime()[0].state == "active"


def test_restore_ignores_corrupt_state(env: Env) -> None:
    (env.core.run_dir / "state.json").write_text("{broken")
    env.core.restore()
    (env.core.run_dir / "state.json").write_text(json.dumps({"radios": "x"}))
    env.core.restore()
    assert env.launcher.spawned == []


@pytest.mark.skipif(not hasattr(os, "geteuid"), reason="POSIX permissions")
def test_state_file_is_private(env: Env) -> None:
    env.core.apply(state(radio(bss("Home"))))
    assert (env.core.run_dir / "state.json").stat().st_mode & 0o777 == 0o600


def test_core_module_has_no_web_dependencies() -> None:
    assert "fastapi" not in core_module.__dict__


def test_no_wifi_support_means_no_radios(env: Env) -> None:
    env.system.fail.add(("iw",))  # e.g. "nl80211 not found" in a container without WiFi
    assert env.core.capabilities() == []
    assert [r.state for r in env.core.runtime()] == []


# --------------------------------------------------------------------------- regulatory domain at start


def steps(env: Env) -> list[str]:
    """Order of the calls that matter for the domain of wap0."""
    out = []
    for c in env.system.calls:
        if c[:2] == ("iw", "reg") and c[2] == "set":
            out.append("reg set")
        elif c[0] == "iw" and c[-1] == "__ap":
            out.append("ap mode")
        elif c[0] == "iw" and c[-1] == "scan":
            out.append("scan")
        elif c[:3] == ("ip", "link", "set") and c[-1] in ("up", "down") and c[4] in ("wap0", "wlan0"):
            out.append(c[-1])
    return out


def firmware(env: Env, location: str = "DE", global_country: str = "00") -> None:
    env.system.firmware_location[0] = location
    env.system.reg_country = global_country


def test_firmware_domain_is_determined_before_hostapd(env: Env) -> None:
    firmware(env)
    env.core.apply(state(radio(bss("Home"))))
    # down for the mode change, never again after the scan
    assert steps(env) == ["down", "ap mode", "up", "reg set", "scan"]
    assert env.system.firmware_domain[0] == "DE"  # still known while hostapd runs
    assert "country_code=DE" in env.launcher.configs[0]
    assert env.core.runtime()[0].state == "active" and env.core.runtime()[0].message == ""


def test_hostapd_uses_the_country_of_the_firmware(env: Env) -> None:
    firmware(env, location="AT")
    env.core.apply(state(radio(bss("Home"))))
    assert "country_code=AT" in env.launcher.configs[0]
    assert "uses country AT instead of DE" in env.core.runtime()[0].message
    env.core.apply(state(radio(bss("Home"))))  # unchanged: no restart
    assert len(env.launcher.spawned) == 1


def test_no_start_without_a_firmware_domain(env: Env) -> None:
    firmware(env, location="00")
    with pytest.raises(HelperError, match="did not determine a regulatory domain after 3 scans") as exc:
        env.core.apply(state(radio(bss("Home"))))
    assert exc.value.code == "apply_failed"
    assert steps(env).count("scan") == 3 and env.launcher.spawned == []


def test_restart_with_changed_config_repeats_the_sequence(env: Env) -> None:
    firmware(env)
    env.core.apply(state(radio(bss("Home"))))
    env.system.calls.clear()
    env.core.apply(state(radio(bss("Home"), channel=11)))  # hostapd takes the interface down when it stops
    assert steps(env) == ["down", "ap mode", "up", "scan"]
    assert env.system.firmware_domain[0] == "DE"


def test_watchdog_repeats_the_sequence(env: Env) -> None:
    firmware(env)
    env.core.apply(state(radio(bss("Home"))))
    env.launcher.spawned[-1].crash()
    env.system.calls.clear()
    env.core.watchdog()
    assert steps(env) == ["down", "ap mode", "up", "scan"]
    assert len(env.launcher.spawned) == 2 and env.system.firmware_domain[0] == "DE"


def test_channels_are_validated_after_the_scan(env: Env) -> None:
    firmware(env)
    real = env.system.iw_list
    blocked = real.replace("* 2437.0 MHz [6] (20.0 dBm)", "* 2437.0 MHz [6] (20.0 dBm) (no IR)")
    assert blocked != real
    original = env.system.run

    def run(tool, args, **kw):  # type: ignore[no-untyped-def]
        env.system.iw_list = real if env.system.firmware_domain.get(0) else blocked
        return original(tool, args, **kw)

    env.system.run = run  # type: ignore[method-assign]
    env.core.apply(state(radio(bss("Home"), channel=6)))  # only allowed once the domain is known
    assert env.core.runtime()[0].state == "active"


def test_invalid_input_is_rejected_before_touching_a_firmware_radio(env: Env) -> None:
    firmware(env)
    with pytest.raises(HelperError) as exc:
        env.core.apply(state(radio(bss("Home", uplink="nope"))))
    assert exc.value.code == "validation_failed" and env.system.changes() == []


def test_failed_validation_keeps_the_current_state_on_rollback(env: Env) -> None:
    env.core.apply(state(radio(bss("Old"))))
    env.core.apply(state(radio(bss("New"))))
    with pytest.raises(HelperError):
        env.core.apply(state(radio(bss("Bad", uplink="nope"))))
    env.core.rollback()
    assert [b.ssid for b in env.core.runtime()[0].bss] == ["New"]


def test_domain_is_determined_at_helper_start_without_saved_state(env: Env) -> None:
    firmware(env)
    env.core.restore()
    assert steps(env) == ["down", "ap mode", "up", "scan"]


def test_domain_set_by_helper_for_ordinary_cards(env: Env) -> None:
    env.system.reg_country = "00"
    env.core.apply(state(radio(bss("Home"))))
    assert "reg set" in steps(env) and "scan" not in steps(env)
    assert "country_code=DE" in env.launcher.configs[0]


def test_unprivileged_container_starts_with_the_domain_of_the_host(env: Env) -> None:
    env.system.reg_country, env.system.reg_set_allowed = "00", False
    env.core.apply(state(radio(bss("Home"))))
    assert env.core.runtime()[0].state == "active" and "scan" not in steps(env)


def test_regulatory_shows_the_firmware_domain_of_a_single_card(env: Env) -> None:
    firmware(env)
    env.system.firmware_domain[0] = "AT"
    env.system.iw_list = env.system.iw_list.split("Wiphy phy1")[0]
    reg = env.core.regulatory()
    assert (reg.country, reg.source) == ("AT", "firmware")


def test_failure_summary_prefers_the_cause_over_the_last_lines() -> None:
    """Real hostapd output of a failed start on the Intel AX210 (ACS picked DFS channel 128)."""
    output = [
        "wap0: DFS-CAC-START freq=5640 chan=128 sec_chan=-1, width=1, seg0=122, seg1=0, cac_time=60s",
        "DFS start_dfs_cac() failed, -1",
        "Interface initialization failed",
        "wap0: interface state DFS->DISABLED",
        "wap0: CTRL-EVENT-TERMINATING",
        "hostapd_free_hapd_data: Interface wap0 wasn't started",
        "nl80211: deinit ifname=wap0 disabled_11b_rates=0",
    ]
    summary = core_module._last_lines(output)
    assert "DFS start_dfs_cac() failed" in summary
    assert "Interface initialization failed" in summary
    assert "deinit" not in summary
    assert core_module._last_lines(["a", "b", "c", "d"]) == " (hostapd: b | c | d)"


def test_the_card_interface_is_never_renamed(env: Env) -> None:
    """After a container stop the card returns to the Proxmox host under its in-container name; the
    container's `lxc.net.N.link` must still match it (first real deployment, 2026-12-03)."""
    env.core.apply(state(radio(bss("Home"), bss("IoT"))))
    env.core.apply(state(radio(bss("Home"))))  # rollback-like change: the base name stays
    env.core.rollback()
    renames = [c for c in env.system.calls if c[:3] == ("ip", "link", "set") and "name" in c]
    assert renames == []
    assert "wlan0" in env.links() and "wap0" not in env.links()
    assert env.core.runtime()[0].bss[0].ifname == "wlan0"


def test_a_card_without_interface_gets_one(env: Env) -> None:
    env.system.links.pop("wlan0")
    env.core.apply(state(radio(bss("Home"))))
    assert ("iw", "phy", "phy0", "interface", "add", "wap0", "type", "managed") in env.system.calls
    assert "interface=wap0" in env.launcher.configs[0]


def test_restore_after_helper_restart_keeps_the_card_name(env: Env) -> None:
    env.core.apply(state(radio(bss("Home"))))
    saved = json.loads((env.core.run_dir / "state.json").read_text())
    assert saved["radios"][0]["base_ifname"] == "wlan0"


def test_capabilities_report_the_card_interface(env: Env) -> None:
    """Shown on the Radios page and used in the configuration preview instead of the logical "wap0"."""
    assert [c.ifname for c in env.core.capabilities()] == ["wlan0", "wlan1"]
    env.core.apply(state(radio(bss("Home"), bss("IoT"))))  # hostapd adds wap0_1 on the same card
    assert env.core._phys(fresh=True)["02:00:00:00:00:00"].cap.ifname == "wlan0"
