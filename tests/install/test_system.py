"""System test: the release bundle installed in an Alpine (OpenRC) or Debian (systemd) container.

The container stands in for the Proxmox LXC container: it runs a real init system, gets an extra
uplink (veth, like a Proxmox `netN`) and a simulated WiFi card (mac80211_hwsim) moved into its
network namespace, like `lxc.net.N.type: phys` does. Tests run in order and build on each other:
install -> HTTPS + first login -> create SSID + apply -> WiFi client connects -> service restart ->
container restart (like a reboot) -> reinstall (upgrade) -> uninstall.

Differences to the real target, stated honestly: a privileged Docker container instead of an
unprivileged LXC container, simulated radios instead of a real card.

Needs Linux, root, docker, 2+ mac80211_hwsim radios, and (set by the CI job "system"):
WAP_SYSTEM_DISTRO=alpine|debian, WAP_BUNDLE=/path/to/wap-<version>.tar.gz
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

DISTRO = os.environ.get("WAP_SYSTEM_DISTRO", "")
BUNDLE = os.environ.get("WAP_BUNDLE", "")
NAME = "wap-system-test"
NETNS = "wapclient"
PASSPHRASE = "system-test-passphrase"  # noqa: S105 - simulated test network
NEW_ADMIN_PASSWORD = "System-Test-Admin-1"  # noqa: S105 - throwaway container

pytestmark = pytest.mark.skipif(
    DISTRO not in ("alpine", "debian") or not BUNDLE or not hasattr(os, "geteuid") or os.geteuid() != 0,
    reason="system test: set WAP_SYSTEM_DISTRO and WAP_BUNDLE, run as root (CI job 'system')",
)


def sh(*argv: str, check: bool = True, timeout: float = 600) -> str:
    res = subprocess.run(list(argv), capture_output=True, text=True, check=False, timeout=timeout)  # noqa: S603
    if check and res.returncode != 0:
        raise AssertionError(f"{' '.join(argv)} failed ({res.returncode}):\n{res.stdout}\n{res.stderr}")
    return res.stdout


def dexec(*argv: str, check: bool = True, timeout: float = 600) -> str:
    return sh("docker", "exec", NAME, *argv, check=check, timeout=timeout)


def wait_for(condition: Callable[[], Any], timeout: float, what: str, interval: float = 2.0) -> Any:
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            value = condition()
            if value:
                return value
        except Exception as exc:  # noqa: BLE001 - retried until the deadline
            last_error = exc
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {what} (last error: {last_error})")


def hwsim_phys() -> list[str]:
    out = []
    for phy in sorted(Path("/sys/class/ieee80211").iterdir(), key=lambda p: int(p.name.removeprefix("phy"))):
        if os.path.basename(os.path.realpath(phy / "device" / "driver")) == "mac80211_hwsim":
            out.append(phy.name)
    return out


def exists(path: str) -> bool:
    return dexec("sh", "-c", f"test -e {path} && echo yes || echo no").strip() == "yes"


def service_active(name: str) -> bool:
    if DISTRO == "debian":
        return dexec("systemctl", "is-active", name, check=False).strip() == "active"
    return "started" in dexec("rc-service", name, "status", check=False)


# --------------------------------------------------------------------------- container lifecycle


class Container:
    def __init__(self, ap_phy_mac: str) -> None:
        self.ap_phy_mac = ap_phy_mac

    @property
    def pid(self) -> str:
        return sh("docker", "inspect", "-f", "{{.State.Pid}}", NAME).strip()

    @property
    def ip(self) -> str:
        return sh("docker", "inspect", "-f", "{{.NetworkSettings.IPAddress}}", NAME).strip()

    def wait_booted(self) -> None:
        if DISTRO == "debian":
            wait_for(
                lambda: (
                    dexec("systemctl", "is-system-running", check=False).strip() in ("running", "degraded")
                ),
                120,
                "systemd boot",
            )
        else:
            wait_for(lambda: exists("/run/openrc/softlevel"), 60, "OpenRC boot")
            wait_for(
                lambda: "default" in dexec("rc-status", "-r", check=False), 60, "OpenRC default runlevel"
            )

    def attach_hardware(self) -> None:
        """What Proxmox does at container start: add the uplink NIC and move the WiFi phy in."""
        pid = self.pid
        sh("ip", "link", "del", "wapsysh", check=False)
        sh("ip", "link", "add", "wapsys", "type", "veth", "peer", "name", "wapsysh")
        sh("ip", "link", "set", "wapsys", "netns", pid)
        sh("ip", "link", "set", "wapsysh", "up")
        dexec("ip", "link", "set", "wapsys", "name", "eth1")
        dexec("ip", "link", "set", "eth1", "up")

        def find_phy() -> str | None:
            return next(
                (
                    p.name
                    for p in Path("/sys/class/ieee80211").iterdir()
                    if (p / "macaddress").read_text().strip() == self.ap_phy_mac
                ),
                None,
            )

        # After a container stop the kernel returns the phy asynchronously (namespace cleanup).
        started = time.time()
        try:
            phy = wait_for(find_phy, 180, "the WiFi phy to return to the host", interval=1)
        except AssertionError:
            for cmd in (
                ["ls", "-l", "/sys/class/ieee80211"],
                ["iw", "dev"],
                ["lsns", "-t", "net"],
                ["sh", "-c", "dmesg | tail -n 40"],
            ):
                print("$", " ".join(cmd), "\n", sh(*cmd, check=False))
            raise
        print(f"phy back on the host after {time.time() - started:.1f} s")
        sh("iw", "phy", phy, "set", "netns", pid)


@pytest.fixture(scope="module")
def ct(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Container]:
    phys = hwsim_phys()
    if len(phys) < 2:
        pytest.skip(f"needs 2 mac80211_hwsim radios, found {phys}")
    ap_mac = Path(f"/sys/class/ieee80211/{phys[0]}/macaddress").read_text().strip()
    client_phy = phys[1]

    sh("docker", "rm", "-f", NAME, check=False)
    image = f"wap-system-{DISTRO}"
    sh("docker", "build", "-q", "-t", image, str(Path(__file__).parent / DISTRO))
    sh(
        "docker",
        "run",
        "-d",
        "--name",
        NAME,
        "--hostname",
        "wap-test",
        "--privileged",
        "--cgroupns=private",
        "--tmpfs",
        "/run",
        "--tmpfs",
        "/run/lock",
        image,
    )
    c = Container(ap_mac)
    c.wait_booted()
    c.attach_hardware()

    sh("ip", "netns", "add", NETNS, check=False)
    sh("iw", "phy", client_phy, "set", "netns", "name", NETNS)

    sh("docker", "cp", BUNDLE, f"{NAME}:/root/bundle.tar.gz")
    dexec("sh", "-c", "cd /root && tar -xzf bundle.tar.gz")
    yield c

    print(dexec("sh", "-c", "cat /var/log/messages 2>/dev/null || journalctl --no-pager -n 300", check=False))
    sh("docker", "rm", "-f", NAME, check=False)
    sh("ip", "netns", "pids", NETNS, check=False)
    for pid in sh("ip", "netns", "pids", NETNS, check=False).split():
        sh("kill", pid, check=False)
    sh("ip", "netns", "del", NETNS, check=False)
    sh("ip", "link", "del", "wapsysh", check=False)


def install(extra: str = "") -> str:
    return dexec("sh", "-c", f"sh /root/wap-[0-9]*/deploy/install.sh {extra}", timeout=900)


class Api:
    def __init__(self, ip: str) -> None:
        self.client = httpx.Client(base_url=f"https://{ip}:8443/api/v1", verify=False, timeout=30)  # noqa: S501

    def login(self, password: str) -> dict[str, Any]:
        r = self.client.post("/auth/login", json={"username": "admin", "password": password})
        assert r.status_code == 200, r.text
        self.client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
        return dict(r.json())

    def get(self, path: str) -> Any:
        r = self.client.get(path)
        assert r.status_code == 200, f"{path}: {r.status_code} {r.text}"
        return r.json()

    def post(self, path: str, body: Any = None, status: int = 200) -> Any:
        r = self.client.post(path, json=body)
        assert r.status_code == status, f"{path}: {r.status_code} {r.text}"
        return r.json() if r.content else None


def wifi_state(api: Api) -> str:
    return str(api.get("/status")["wifi"]["state"])


# --------------------------------------------------------------------------- tests (in order)


STATE: dict[str, Any] = {}


def test_install(ct: Container) -> None:
    out = install()
    assert "Login: admin" in out, out
    assert dexec("id", "-u", "wap").strip().isdigit()
    perms = dexec(
        "stat",
        "-c",
        "%a %U %G",
        "/etc/wap/wap.toml",
        "/etc/wap/tls/key.pem",
        "/var/lib/wap",
        "/root/wap-initial-password",
    ).split("\n")
    assert perms[:4] == ["640 root wap", "640 root wap", "700 wap wap", "600 root root"], perms
    assert service_active("wap-helper") and service_active("wap-web")
    if DISTRO == "alpine":
        assert "syslog" in dexec("rc-update", "show", "boot")
    ps = dexec("ps", "-o", "user,args") if DISTRO == "alpine" else dexec("ps", "-eo", "user,args")
    web = [line for line in ps.splitlines() if "python /opt/wap/venv/bin/wap-web" in line]
    assert web and all(line.split()[0] == "wap" for line in web), ps  # web app does not run as root


def test_https_and_first_login(ct: Container) -> None:
    api = Api(ct.ip)
    health = wait_for(lambda: api.get("/healthz"), 60, "web interface")
    assert health["ok"] and health["simulated"] is False
    pw = dexec("cat", "/root/wap-initial-password").strip()
    assert api.login(pw)["must_change_password"] is True
    r = api.client.get("/radios")
    assert r.status_code == 403  # password change required first
    session = api.post("/auth/password", {"current_password": pw, "new_password": NEW_ADMIN_PASSWORD})
    api.client.headers["X-CSRF-Token"] = session["csrf_token"]  # the session is renewed on password change
    radios = wait_for(lambda: [r for r in api.get("/radios") if r["present"]], 30, "radio detection")
    assert radios[0]["id"] == ct.ap_phy_mac and radios[0]["capabilities"]["ap_supported"]
    uplinks = {u["id"]: u for u in api.get("/uplinks")}
    assert {"eth0", "eth1"} <= set(uplinks) and uplinks["eth0"]["is_management"]
    STATE["api"] = api


def test_apply_and_client_connects(ct: Container, tmp_path: Path) -> None:
    api: Api = STATE["api"]
    api.post(
        "/networks",
        {
            "ssid": "wap-system-test",
            "passphrase": PASSPHRASE,
            "security": "wpa2",
            "radio_id": ct.ap_phy_mac,
            "uplink_id": "eth1",
        },
        status=201,
    )
    api.post("/config/apply", status=202)
    wait_for(lambda: api.get("/config/state")["phase"] == "idle", 120, "apply to finish")
    state = api.get("/config/state")
    assert state["last_result"] == "success", state
    wait_for(lambda: wifi_state(api) == "active", 60, "WiFi active")
    links = json.loads(dexec("ip", "-j", "link", "show"))
    assert any(link["ifname"] == "br-eth1" for link in links)

    ifname = next(
        line.split()[1]
        for line in sh("ip", "netns", "exec", NETNS, "iw", "dev").splitlines()
        if line.strip().startswith("Interface")
    )
    mac = sh("ip", "netns", "exec", NETNS, "cat", f"/sys/class/net/{ifname}/address").strip()
    conf = tmp_path / "wpa.conf"
    conf.write_text(f'network={{\n  ssid="wap-system-test"\n  key_mgmt=WPA-PSK\n  psk="{PASSPHRASE}"\n}}\n')
    sh("ip", "netns", "exec", NETNS, "ip", "link", "set", ifname, "up")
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
        "-P",
        str(tmp_path / "wpa.pid"),
    )
    wait_for(lambda: mac in json.dumps(api.get("/clients")), 60, "client in the client list")


def test_helper_restart_restores_wifi(ct: Container) -> None:
    api: Api = STATE["api"]
    if DISTRO == "debian":
        dexec("systemctl", "restart", "wap-helper")
    else:
        dexec("rc-service", "wap-helper", "restart")
    wait_for(lambda: service_active("wap-helper") and service_active("wap-web"), 60, "services")
    api = Api(ct.ip)
    wait_for(lambda: api.login(NEW_ADMIN_PASSWORD), 60, "login after restart")
    wait_for(lambda: wifi_state(api) == "active", 90, "WiFi active after helper restart")
    STATE["api"] = api


def test_container_restart_restores_wifi(ct: Container) -> None:
    sh("docker", "restart", NAME)  # like a reboot: /run is empty, the phy returned to the "host"
    ct.wait_booted()
    ct.attach_hardware()  # like the Proxmox hookscript: hardware appears after init started
    api = Api(ct.ip)
    wait_for(lambda: api.login(NEW_ADMIN_PASSWORD), 90, "login after container restart")
    wait_for(lambda: wifi_state(api) == "active", 150, "WiFi restored after container restart")
    STATE["api"] = api


def test_reinstall_upgrades_in_place(ct: Container) -> None:
    out = install()
    assert "Login: admin" not in out  # admin exists: no new password
    api = Api(ct.ip)
    wait_for(lambda: api.login(NEW_ADMIN_PASSWORD), 60, "login after upgrade")
    wait_for(lambda: wifi_state(api) == "active", 90, "WiFi active after upgrade")
    assert len(api.get("/networks")) == 1


def test_uninstall(ct: Container) -> None:
    dexec("sh", "/opt/wap/uninstall.sh")
    assert not exists("/opt/wap") and exists("/etc/wap/wap.toml") and exists("/var/lib/wap")
    assert not service_active("wap-web")
    dexec("sh", "-c", "sh /root/wap-[0-9]*/deploy/uninstall.sh --purge")
    assert dexec("id", "wap", check=False) == ""
    assert not exists("/etc/wap") and not exists("/var/lib/wap")
