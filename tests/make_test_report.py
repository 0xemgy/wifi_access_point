"""Create TEST_REPORT.md from the JUnit XML files of a CI run (standard library only).

    python tests/make_test_report.py RESULTS_DIR [--output TEST_REPORT.md] [--commit SHA] [--run-url URL]

RESULTS_DIR is searched recursively for junit-*.xml (the CI job "report" downloads all test
artifacts there). The report states for every feature at which *verification level* it was tested.
Real WiFi hardware is never claimed: that column is always "not verified" until a person tests on
real hardware and documents it here by hand.
"""

# ruff: noqa: E501  (Markdown text lines)
from __future__ import annotations

import argparse
import datetime as dt
import xml.etree.ElementTree as ET  # noqa: S405 - parses our own CI output, not untrusted input
from dataclasses import dataclass, field
from pathlib import Path

# file name stem -> (suite title, verification level)
SUITES: dict[str, tuple[str, str]] = {
    "junit-backend-py3.12": ("Backend: unit, API, helper logic (Ubuntu, Python 3.12)", "mock"),
    "junit-backend-py3.13": ("Backend: unit, API, helper logic (Ubuntu, Python 3.13)", "mock"),
    "junit-backend-alpine": ("Backend: unit, API, helper logic (Alpine container)", "mock"),
    "junit-backend-windows": ("Backend: unit, API, helper logic (Windows)", "mock"),
    "junit-frontend": ("Frontend: unit and component tests (Vitest)", "mock"),
    "junit-e2e": ("End-to-end: browser against the app in mock mode (Playwright)", "mock"),
    "junit-hwsim": ("Linux integration: helper + real hostapd on mac80211_hwsim radios", "hwsim"),
    "junit-system-alpine": ("System: installer + services in an Alpine container, hwsim radio", "system"),
    "junit-system-debian": ("System: installer + services in a Debian container, hwsim radio", "system"),
}

LEVELS = {
    "mock": "Mock: simulated hardware (YAML profiles) or a simulated Linux system; no kernel WiFi involved",
    "hwsim": "hwsim: Linux kernel WiFi stack with simulated radios (mac80211_hwsim), real hostapd and "
    "wpa_supplicant; no real driver, firmware or radio",
    "system": "System: release bundle installed in a privileged Docker container with a real init system and "
    "a simulated radio moved into it (stand-in for the Proxmox LXC container)",
    "hardware": "Real hardware: a real WiFi card in a real Proxmox LXC container",
}

# feature -> suites that test it
FEATURES: list[tuple[str, list[str]]] = [
    (
        "Login, sessions, CSRF, lockout, forced password change",
        ["junit-backend-py3.12", "junit-e2e", "junit-system-alpine"],
    ),
    (
        "SSID management (create, edit, disable, delete, passphrase)",
        ["junit-backend-py3.12", "junit-frontend", "junit-e2e"],
    ),
    (
        "Validation against hardware limits (SSID count, bands, channels, DFS, WPA3, TX power)",
        ["junit-backend-py3.12", "junit-hwsim"],
    ),
    ("hostapd configuration generation", ["junit-backend-py3.12", "junit-hwsim"]),
    ("Multiple SSIDs on one radio (multi-BSS)", ["junit-backend-py3.12", "junit-hwsim"]),
    (
        "Bridge assignment (SSID to network connection)",
        ["junit-backend-py3.12", "junit-hwsim", "junit-system-debian"],
    ),
    ("Management address moved to bridge and back", ["junit-backend-py3.12", "junit-hwsim"]),
    ("WPA2 client association", ["junit-hwsim", "junit-system-alpine", "junit-system-debian"]),
    ("WPA3 (SAE) client association", ["junit-hwsim"]),
    ("Apply, automatic rollback, revision restore", ["junit-backend-py3.12", "junit-e2e", "junit-hwsim"]),
    ("hostapd crash detection and restart", ["junit-backend-py3.12", "junit-hwsim"]),
    ("Connected clients list", ["junit-backend-py3.12", "junit-e2e", "junit-hwsim", "junit-system-alpine"]),
    ("Backup export/import", ["junit-backend-py3.12", "junit-e2e"]),
    ("Secrets never in logs, API responses, audit log, diagnostics", ["junit-backend-py3.12", "junit-hwsim"]),
    ("Privileged helper: allowlist, input checks, peer check", ["junit-backend-py3.12"]),
    ("Installation, services, upgrade, uninstall (Alpine/OpenRC)", ["junit-system-alpine"]),
    ("Installation, services, upgrade, uninstall (Debian/systemd)", ["junit-system-debian"]),
    ("WiFi restored after service and container restart", ["junit-system-alpine", "junit-system-debian"]),
    ("Web interface on desktop and mobile", ["junit-frontend", "junit-e2e"]),
]

NOT_VERIFIED = [
    "Any real WiFi card, driver or firmware (capability detection is fixture-tested for several card types, "
    "but only hwsim ran for real)",
    "Moving a real WiFi card into a Proxmox LXC container (`lxc.net.N.type: phys`, hookscript)",
    "Unprivileged LXC container permissions (tests used privileged Docker containers)",
    "Regulatory domain behaviour on the colleague's host; DFS radar detection on real channels",
    "Automatic channel selection (ACS): hwsim provides no survey data, so it is only unit-tested",
    "Radio range, throughput, transmit power effects, roaming between SSIDs",
    "Client IP addresses on networks other than the management network (by design usually unknown)",
]


@dataclass
class Suite:
    stem: str
    tests: int = 0
    failures: int = 0
    errors: int = 0
    skipped: int = 0
    seconds: float = 0.0
    skipped_cases: list[tuple[str, str]] = field(default_factory=list)
    failed_cases: list[tuple[str, str]] = field(default_factory=list)

    @property
    def passed(self) -> int:
        return self.tests - self.failures - self.errors - self.skipped

    @property
    def ok(self) -> bool:
        return self.tests > 0 and self.failures == 0 and self.errors == 0


def parse(path: Path) -> Suite:
    suite = Suite(path.stem)
    root = ET.parse(path).getroot()  # noqa: S314 - own CI output
    for case in root.iter("testcase"):
        suite.tests += 1
        suite.seconds += float(case.get("time") or 0)
        name = f"{case.get('classname', '')}::{case.get('name', '')}".strip(":")
        if (s := case.find("skipped")) is not None:
            suite.skipped += 1
            suite.skipped_cases.append((name, (s.get("message") or s.text or "").strip()))
        elif (f := case.find("failure")) is not None or (f := case.find("error")) is not None:
            if f.tag == "failure":
                suite.failures += 1
            else:
                suite.errors += 1
            suite.failed_cases.append((name, (f.get("message") or "").strip()[:200]))
    return suite


def load(results: Path) -> dict[str, Suite]:
    suites: dict[str, Suite] = {}
    for path in sorted(results.rglob("junit-*.xml")):
        suites[path.stem] = parse(path)
    return suites


def status(suite: Suite | None) -> str:
    if suite is None:
        return "not run"
    return "passed" if suite.ok else "FAILED"


def render(suites: dict[str, Suite], commit: str = "", run_url: str = "") -> str:
    now = dt.datetime.now(dt.UTC).strftime("%Y-%m-%d %H:%M UTC")
    total = sum(s.tests for s in suites.values())
    failed = sum(s.failures + s.errors for s in suites.values())
    skipped = sum(s.skipped for s in suites.values())
    out = [
        "# Test report",
        "",
        f"Generated {now}"
        + (f" for commit `{commit[:12]}`" if commit else "")
        + (f" ([CI run]({run_url}))" if run_url else "")
        + ".",
        "",
        "> **Not verified on real WiFi hardware.** All results below come from simulated hardware: mock profiles,",
        "> a simulated Linux system, or Linux kernel radios simulated by `mac80211_hwsim`. No test ran on a real WiFi",
        "> card or in a real Proxmox LXC container. See [Not hardware-verified](#not-hardware-verified).",
        "",
        f"**Overall: {total} tests, {total - failed - skipped} passed, {failed} failed, {skipped} skipped.**",
        "",
        "## Verification levels",
        "",
        "| Level | Meaning |",
        "|---|---|",
        *[f"| {k} | {v} |" for k, v in LEVELS.items()],
        "",
        "## Test suites",
        "",
        "| Suite | Level | Tests | Passed | Failed | Skipped | Time |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for stem, (title, level) in SUITES.items():
        s = suites.get(stem)
        if s is None:
            out.append(f"| {title} | {level} | – | – | – | – | not run |")
        else:
            out.append(
                f"| {title} | {level} | {s.tests} | {s.passed} | {s.failures + s.errors} | {s.skipped} "
                f"| {s.seconds:.0f} s |"
            )
    for stem, s in suites.items():
        if stem not in SUITES:
            out.append(
                f"| {stem} | ? | {s.tests} | {s.passed} | {s.failures + s.errors} | {s.skipped} | "
                f"{s.seconds:.0f} s |"
            )
    out += [
        "",
        "Not in JUnit form: static checks (ruff, mypy, bandit, pip-audit, ESLint, TypeScript, npm audit, shellcheck,",
        "`systemd-analyze verify`) run in the same CI pipeline and must pass for it to be green.",
        "",
        "## Features by verification level",
        "",
        "| Feature | Mock | hwsim | System | Real hardware |",
        "|---|---|---|---|---|",
    ]
    for feature, stems in FEATURES:
        cells = []
        for level in ("mock", "hwsim", "system"):
            relevant = [suites.get(st) for st in stems if SUITES.get(st, ("", ""))[1] == level]
            if not relevant:
                cells.append("–")
            elif all(r is not None and r.ok for r in relevant):
                cells.append("✅ passed")
            elif any(r is not None and not r.ok for r in relevant):
                cells.append("❌ failed")
            else:
                cells.append("not run")
        out.append(f"| {feature} | {' | '.join(cells)} | **not verified** |")
    out += ["", "## Not hardware-verified", ""]
    out += [f"- {item}" for item in NOT_VERIFIED]
    skipped_cases = [(st, n, m) for st, s in suites.items() for n, m in s.skipped_cases]
    out += ["", "## Skipped tests", ""]
    if skipped_cases:
        out += [f"- `{st}`: {n} – {m or 'no reason given'}" for st, n, m in skipped_cases]
        out.append("")
        out.append(
            "(Tests that need Linux, root or hwsim are skipped on Windows and run in the Linux jobs instead.)"
        )
    else:
        out.append("None.")
    failed_cases = [(st, n, m) for st, s in suites.items() for n, m in s.failed_cases]
    if failed_cases:
        out += ["", "## Failures", ""]
        out += [f"- `{st}`: {n} – {m}" for st, n, m in failed_cases]
    out += [
        "",
        "## Real hardware results",
        "",
        "_None yet._ After the first deployment on the colleague's Proxmox host, record here what was tested by hand",
        "(card model, Proxmox version, container type, which features worked) using",
        "[docs/checklist.md](docs/checklist.md).",
        "",
    ]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("results", type=Path)
    p.add_argument("--output", type=Path, default=Path("TEST_REPORT.md"))
    p.add_argument("--commit", default="")
    p.add_argument("--run-url", default="")
    args = p.parse_args(argv)
    suites = load(args.results)
    if not suites:
        print(f"no junit-*.xml found in {args.results}")
        return 1
    args.output.write_text(render(suites, args.commit, args.run_url), encoding="utf-8", newline="\n")
    print(f"wrote {args.output} ({len(suites)} suites)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
