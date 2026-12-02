"""A small simulated Linux system for testing `wap.helper` without root, hardware or Linux.

`FakeSystem` answers the `ip`/`iw`/`hostapd` commands the helper uses and keeps interface,
bridge, address and route state, so tests can assert on the resulting system state.
`FakeLauncher` simulates hostapd processes (incl. BSS interfaces and failures), `FakeCtrl`
the hostapd control interface.
"""

from __future__ import annotations

import collections
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from wap.helper.tools import CommandError, Result

FIXTURES = Path(__file__).parent / "fixtures" / "helper"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text()


@dataclass
class FakeLink:
    name: str
    mac: str
    link_type: str = "ether"
    kind: str = ""
    up: bool = True
    master: str | None = None
    addrs: list[tuple[str, str, str]] = field(default_factory=list)  # (family, cidr, scope)
    phy_index: int | None = None  # wireless interfaces only
    wtype: str = "managed"


class FakeSystem:
    def __init__(self, iw_list: str | None = None) -> None:
        self.iw_list = iw_list if iw_list is not None else fixture("iw_list_hwsim.txt")
        self.links: dict[str, FakeLink] = {
            "lo": FakeLink("lo", "00:00:00:00:00:00", "loopback", addrs=[("inet", "127.0.0.1/8", "host")]),
            "eth0": FakeLink(
                "eth0", "bc:24:11:00:00:01", kind="veth", addrs=[("inet", "192.168.1.50/24", "global")]
            ),
            "eth1": FakeLink("eth1", "bc:24:11:00:00:02", kind="veth"),
            "wlan0": FakeLink("wlan0", "02:00:00:00:00:00", phy_index=0),
            "wlan1": FakeLink("wlan1", "02:00:00:00:01:00", phy_index=1),
        }
        self.routes: list[dict[str, Any]] = [
            {"dst": "default", "gateway": "192.168.1.1", "dev": "eth0", "protocol": "static"},
            {"dst": "192.168.1.0/24", "dev": "eth0", "protocol": "kernel", "scope": "link"},
        ]
        self.calls: list[tuple[str, ...]] = []
        self.fail: set[tuple[str, ...]] = set()  # argv prefixes that fail
        self.txpower: dict[str, str] = {}
        self.survey = True
        self.reg_country = "DE"  # global domain
        self.reg_set_allowed = True
        # Firmware-managed cards (Intel): phy index -> country found by a scan, and the current domain,
        # which is lost whenever the interface goes down.
        self.firmware_location: dict[int, str] = {}
        self.firmware_domain: dict[int, str] = {}

    # ------------------------------------------------------------------ Runner protocol

    def path(self, tool: str) -> str:
        return f"/usr/sbin/{tool}"

    def run(self, tool: str, args: Sequence[str], *, check: bool = True, timeout: float = 15.0) -> Result:
        argv = (tool, *args)
        self.calls.append(argv)
        for prefix in self.fail:
            if argv[: len(prefix)] == prefix:
                if check:
                    raise CommandError(argv, 2, "simulated failure")
                return Result(2, "", "simulated failure")
        try:
            out = self._handle(list(argv))
        except KeyError as exc:
            if check:
                raise CommandError(argv, 1, f"Cannot find device {exc}") from exc
            return Result(1, "", f"Cannot find device {exc}")
        return Result(1, "", out) if tool == "hostapd" else Result(0, out, "")  # hostapd -v: stderr, exit 1

    def changes(self) -> list[tuple[str, ...]]:
        """Calls that modify the system (everything except queries)."""
        queries = {("iw", "list"), ("iw", "dev"), ("ip", "-j")}
        return [
            c
            for c in self.calls
            if c[:3] != ("iw", "reg", "get")
            and not (c[:2] in queries and (len(c) < 4 or c[0] == "ip" or c[3] == "survey"))
        ]

    # ------------------------------------------------------------------ command handling

    def _handle(self, a: list[str]) -> str:
        if a[0] == "hostapd":
            return "hostapd v2.11\nUser space daemon for IEEE 802.11 AP management"
        if a[0] == "iw":
            return self._iw(a[1:])
        return self._ip(a[1:])

    def _iw(self, a: list[str]) -> str:
        if a == ["list"]:
            return self.iw_list
        if a == ["dev"]:
            return self._iw_dev()
        if a == ["reg", "get"]:
            return self._reg_get()
        if a[:2] == ["reg", "set"]:
            if not self.reg_set_allowed:
                raise KeyError("Operation not permitted")
            self.reg_country = a[2]
            return ""
        if a[0] == "dev" and a[2:] == ["set", "type", "__ap"]:
            if self.links[a[1]].up:
                raise CommandError(a, 240, "Device or resource busy (-16)")
            self.links[a[1]].wtype = "AP"
            return ""
        if a[0] == "dev" and a[2:] == ["scan"]:
            link = self.links[a[1]]
            assert link.up and link.wtype == "AP"
            if link.phy_index in self.firmware_location:
                self.firmware_domain[link.phy_index] = self.firmware_location[link.phy_index]
            return ""
        if a[0] == "dev" and a[2:] == ["survey", "dump"]:
            return fixture("iw_survey.txt") if self.survey else ""
        if a[0] == "dev" and a[2] == "del":
            self.links.pop(a[1])
            return ""
        if a[0] == "dev" and a[2:4] == ["set", "txpower"]:
            self.links[a[1]]  # noqa: B018 - KeyError if missing
            self.txpower[a[1]] = " ".join(a[4:])
            return ""
        if a[0] == "phy" and a[2:4] == ["interface", "add"]:
            index = int(a[1].removeprefix("phy"))
            self.links[a[4]] = FakeLink(a[4], f"02:00:00:00:{index:02x}:00", phy_index=index)
            return ""
        raise AssertionError(f"unexpected iw command {a}")

    def _reg_get(self) -> str:
        out = f"global\ncountry {self.reg_country}: DFS-{'ETSI' if self.reg_country == 'DE' else 'UNSET'}\n"
        for index in self.firmware_location:
            out += (
                f"\nphy#{index} (self-managed)\ncountry {self.firmware_domain.get(index, '00')}: DFS-UNSET\n"
            )
        return out

    def link_down(self, link: FakeLink) -> None:
        link.up = False
        if link.phy_index is not None:
            self.firmware_domain.pop(link.phy_index, None)

    def _iw_dev(self) -> str:
        by_phy: dict[int, list[FakeLink]] = collections.defaultdict(list)
        for link in self.links.values():
            if link.phy_index is not None:
                by_phy[link.phy_index].append(link)
        out = []
        for index in sorted(by_phy, reverse=True):
            out.append(f"phy#{index}")
            for link in by_phy[index]:
                out += [f"\tInterface {link.name}", f"\t\taddr {link.mac}", f"\t\ttype {link.wtype}"]
        return "\n".join(out) + "\n"

    def _ip(self, a: list[str]) -> str:
        if a[:3] == ["-j", "-d", "addr"]:
            return json.dumps([self._link_json(link) for link in self.links.values()])
        if a[:2] == ["-j", "neigh"]:
            return json.dumps(
                [
                    {
                        "dst": "192.168.1.23",
                        "dev": "br-eth0",
                        "lladdr": "aa:bb:cc:00:00:01",
                        "state": ["REACHABLE"],
                    }
                ]
            )
        if a[0] == "-j" and a[2:4] == ["route", "show"]:
            if a[1] == "-6":
                return "[]"
            if a[4] == "default":
                return json.dumps([r for r in self.routes if r["dst"] == "default"])
            self.links[a[5]]  # noqa: B018 - KeyError if missing
            return json.dumps(
                [{k: v for k, v in r.items() if k != "dev"} for r in self.routes if r["dev"] == a[5]]
            )
        if a[0] in ("-4", "-6") and a[1:3] == ["route", "replace"]:
            dst, rest = a[3], a[4:]
            route = {"dst": dst, "dev": rest[rest.index("dev") + 1], "protocol": "static"}
            if "via" in rest:
                route["gateway"] = rest[rest.index("via") + 1]
            self.routes = [r for r in self.routes if r["dst"] != dst] + [route]
            return ""
        if a[:2] == ["link", "add"]:  # link add name X type bridge
            self.links[a[3]] = FakeLink(a[3], "aa:aa:aa:aa:aa:aa", kind="bridge", up=False)
            return ""
        if a[:2] == ["link", "del"]:
            name = a[3]
            self.links.pop(name)
            for link in self.links.values():
                if link.master == name:
                    link.master = None
            self._drop_routes(name)
            return ""
        if a[:3] == ["link", "set", "dev"]:
            link = self.links[a[3]]
            op = a[4:]
            if op == ["up"]:
                link.up = True
            elif op == ["down"]:
                self.link_down(link)
            elif op[0] == "name":
                if link.up:
                    raise CommandError(a, 2, "Device or resource busy")
                del self.links[link.name]
                link.name = op[1]
                self.links[link.name] = link
            elif op[0] == "master":
                self.links[op[1]]  # noqa: B018 - KeyError if missing
                link.master = op[1]
            elif op == ["nomaster"]:
                link.master = None
            elif op[0] == "address":
                link.mac = op[1]
            else:
                raise AssertionError(f"unexpected ip link set {op}")
            return ""
        if a[0] == "addr" and a[1] in ("add", "del"):
            cidr, dev = a[2], a[4]
            link = self.links[dev]
            family = "inet6" if ":" in cidr else "inet"
            if a[1] == "add":
                link.addrs.append((family, cidr, "global"))
                net = _network(cidr)
                self.routes.append({"dst": net, "dev": dev, "protocol": "kernel", "scope": "link"})
            else:
                link.addrs = [x for x in link.addrs if x[1] != cidr]
                self._drop_routes(dev)
            return ""
        raise AssertionError(f"unexpected ip command {a}")

    def _drop_routes(self, dev: str) -> None:
        self.routes = [r for r in self.routes if r["dev"] != dev]

    def _link_json(self, link: FakeLink) -> dict[str, Any]:
        d: dict[str, Any] = {
            "ifname": link.name,
            "flags": ["BROADCAST", "MULTICAST", *(["UP", "LOWER_UP"] if link.up else [])],
            "operstate": "UP" if link.up else "DOWN",
            "link_type": link.link_type,
            "address": link.mac,
            "addr_info": [
                {"family": f, "local": c.split("/")[0], "prefixlen": int(c.split("/")[1]), "scope": s}
                for f, c, s in link.addrs
            ],
        }
        if link.kind:
            d["linkinfo"] = {"info_kind": link.kind}
        if link.master:
            d["master"] = link.master
        return d

    def wifi_names(self, phy_index: int) -> list[str]:
        return sorted(n for n, link in self.links.items() if link.phy_index == phy_index)


def _network(cidr: str) -> str:
    addr, prefix = cidr.split("/")
    if ":" in addr:
        return cidr
    parts = addr.split(".")
    return ".".join(parts[:3] + ["0"]) + f"/{prefix}"


# --------------------------------------------------------------------------- hostapd


class FakeProcess:
    _next_pid = 1000

    def __init__(self, argv: Sequence[str], exit_code: int | None, output: list[str]) -> None:
        FakeProcess._next_pid += 1
        self.pid = FakeProcess._next_pid
        self.argv = list(argv)
        self.exit_code = exit_code
        self.output: collections.deque[str] = collections.deque(output, maxlen=40)
        self.terminated = False
        self.on_exit: Callable[[], None] | None = None

    def poll(self) -> int | None:
        return self.exit_code

    def terminate(self) -> None:
        self.terminated = True
        if self.exit_code is None:
            self.exit_code = 0
            if self.on_exit:
                self.on_exit()

    def crash(self, code: int = 1) -> None:
        self.exit_code = code
        if self.on_exit:
            self.on_exit()

    def kill(self) -> None:
        self.terminate()

    def wait(self, timeout: float) -> int | None:
        return self.exit_code


@dataclass
class Behaviour:
    exit_code: int | None = None  # None: keeps running
    output: list[str] = field(default_factory=list)
    state: str = "ENABLED"


class FakeCtrl:
    def __init__(self) -> None:
        self.status: dict[str, dict[str, str]] = {}
        self.stations: dict[str, list[tuple[str, dict[str, str]]]] = {}

    def request(self, ifname: str, command: str) -> str:
        from wap.helper.hostapd import CtrlError

        if ifname not in self.status:
            raise CtrlError(f"no control socket for {ifname}")
        if command == "STATUS":
            return "\n".join(f"{k}={v}" for k, v in self.status[ifname].items()) + "\n"
        stas = self.stations.get(ifname, [])
        if command == "STA-FIRST":
            index = 0
        elif command.startswith("STA-NEXT "):
            macs = [m for m, _ in stas]
            index = macs.index(command.split()[1]) + 1
        else:
            return "UNKNOWN COMMAND\n"
        if index >= len(stas):
            return ""
        mac, kv = stas[index]
        return mac + "\n" + "\n".join(f"{k}={v}" for k, v in kv.items()) + "\n"


class FakeLauncher:
    """Starts simulated hostapd processes. `behaviours` is consumed per spawn (default: success)."""

    def __init__(self, system: FakeSystem, ctrl: FakeCtrl) -> None:
        self.system = system
        self.ctrl = ctrl
        self.behaviours: list[Behaviour] = []
        self.spawned: list[FakeProcess] = []
        self.configs: list[str] = []

    def spawn(self, argv: Sequence[str], mask: Callable[[str], str]) -> FakeProcess:
        conf = Path(argv[-1]).read_text()
        self.configs.append(conf)
        b = self.behaviours.pop(0) if self.behaviours else Behaviour()
        proc = FakeProcess(argv, b.exit_code, [mask(line) for line in b.output])
        self.spawned.append(proc)
        if b.exit_code is None:
            proc.on_exit = self._bring_up(conf, b.state)
        return proc

    def _bring_up(self, conf: str, state: str) -> Callable[[], None]:
        ifnames, bridges = [], []
        channel = "0"
        for line in conf.splitlines():
            key, _, value = line.partition("=")
            if key in ("interface", "bss"):
                ifnames.append(value)
            elif key == "bridge":
                bridges.append(value)
            elif key == "channel":
                channel = "6" if value == "acs_survey" else value
        base = self.system.links[ifnames[0]]
        if base.wtype != "AP":  # hostapd has to take the interface down to change its mode
            self.system.link_down(base)
        for i, (ifname, br) in enumerate(zip(ifnames, bridges, strict=True)):
            if i > 0:
                mac = base.mac[:-2] + f"{int(base.mac[-2:], 16) + i:02x}"
                self.system.links[ifname] = FakeLink(ifname, mac, phy_index=base.phy_index, wtype="AP")
            self.system.links[ifname].master = br
            self.system.links[ifname].wtype = "AP"
            self.system.links[ifname].up = True
        status = {"state": state, "channel": channel}
        for i, ifname in enumerate(ifnames):
            status[f"bss[{i}]"] = ifname
            status[f"bssid[{i}]"] = self.system.links[ifname].mac
        self.ctrl.status[ifnames[0]] = status
        for ifname in ifnames:
            self.ctrl.status.setdefault(ifname, status)

        def tear_down() -> None:  # what hostapd does when it exits
            for i, ifname in enumerate(ifnames):
                self.ctrl.status.pop(ifname, None)
                if i > 0:
                    self.system.links.pop(ifname, None)
                elif ifname in self.system.links:
                    self.system.links[ifname].master = None
                    if base.phy_index in self.system.firmware_location:
                        self.system.link_down(base)
                        base.wtype = "managed"

        return tear_down
