"""Fixtures for the mac80211_hwsim integration tests (Linux, root, CI only).

Environment prepared by the CI job (.github/workflows/ci.yml, job "hwsim"):
- `modprobe mac80211_hwsim radios=3`, regulatory domain set to DE (like on the Proxmox host)
- packages: hostapd, wpasupplicant, iw, iproute2
- WAP_HWSIM=1

Layout created here: radios 0 and 1 are used by the access point; radio 2 is moved into the
network namespace "wapsta" and acts as a WiFi client (wpa_supplicant). Two veth pairs act as
uplinks: `wapup1` (no IP) and `wapup2` (IP 10.99.2.1/24 plus a route, to test that addresses
move to the bridge and back, risk R4).
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

NETNS = "wapsta"
UPLINKS = ("wapup1", "wapup2")


def sh(*argv: str, check: bool = True) -> str:
    res = subprocess.run(list(argv), capture_output=True, text=True, check=False)  # noqa: S603 - test commands
    if check and res.returncode != 0:
        raise RuntimeError(f"{' '.join(argv)} failed: {res.stderr or res.stdout}")
    return res.stdout


def hwsim_phys() -> list[str]:
    base = Path("/sys/class/ieee80211")
    phys = []
    for phy in sorted(base.iterdir(), key=lambda p: int(p.name.removeprefix("phy"))):
        if os.path.basename(os.path.realpath(phy / "device" / "driver")) == "mac80211_hwsim":
            phys.append(phy.name)
    return phys


@pytest.fixture(scope="session")
def lab(tmp_path_factory: pytest.TempPathFactory) -> Iterator[dict[str, object]]:
    if os.environ.get("WAP_HWSIM") != "1":
        pytest.skip("set WAP_HWSIM=1 (CI job 'hwsim') to run the mac80211_hwsim integration tests")
    if not sys.platform.startswith("linux") or os.geteuid() != 0:
        pytest.skip("needs Linux and root")
    phys = hwsim_phys()
    if len(phys) < 3:
        pytest.skip(f"needs 3 mac80211_hwsim radios, found {phys}")

    work = tmp_path_factory.mktemp("hwsim")
    sh("ip", "netns", "add", NETNS)
    sh("iw", "phy", phys[2], "set", "netns", "name", NETNS)
    for up in UPLINKS:
        sh("ip", "link", "add", up, "type", "veth", "peer", "name", f"{up}p")
        sh("ip", "link", "set", "dev", up, "up")
        sh("ip", "link", "set", "dev", f"{up}p", "up")
    sh("ip", "addr", "add", "10.99.2.1/24", "dev", "wapup2")
    sh("ip", "route", "add", "10.98.0.0/16", "via", "10.99.2.254", "dev", "wapup2")

    sock = work / "helper.sock"
    log_path = Path(os.environ.get("WAP_HWSIM_LOG", work / "helper.log"))
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log = open(log_path, "w")  # noqa: SIM115 - closed in teardown
    proc = subprocess.Popen(  # noqa: S603 - starts the helper under test
        [
            sys.executable,
            "-m",
            "wap.helper.server",
            "--socket",
            str(sock),
            "--run-dir",
            str(work / "run"),
            "--allow-user",
            "root",
            "--group",
            "root",
            "--log-level",
            "DEBUG",
        ],
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    deadline = time.time() + 15
    while not sock.exists():
        if proc.poll() is not None or time.time() > deadline:
            log.close()
            raise RuntimeError("helper did not start:\n" + log_path.read_text())
        time.sleep(0.1)

    yield {"socket": sock, "work": work, "phys": phys, "helper": proc, "log": log_path}

    proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(15)
    except subprocess.TimeoutExpired:
        proc.kill()
    log.close()
    sh("ip", "netns", "pids", NETNS, check=False)
    for pid in sh("ip", "netns", "pids", NETNS, check=False).split():
        sh("kill", pid, check=False)
    sh("ip", "netns", "del", NETNS, check=False)
    for up in UPLINKS:
        sh("ip", "link", "del", up, check=False)
        sh("ip", "link", "del", f"br-{up}", check=False)
