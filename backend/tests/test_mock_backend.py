"""The simulated hardware itself: profiles, client simulation, fault injection, isolation."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from wap.backends.base import ApplyError
from wap.backends.mock import MockBackend, load_profile
from wap.backends.mock.profile import ProfileError, parse_profile
from wap.core.models import DesiredBss, DesiredRadio, DesiredState

from .conftest import MOCK_DIR, RADIO_A, FakeClock

PROFILES = sorted(MOCK_DIR.glob("*.yaml"))


@pytest.mark.parametrize("path", PROFILES, ids=lambda p: p.name)
def test_all_shipped_profiles_load(path: Path) -> None:
    p = load_profile(path)
    assert p.radios and p.uplinks
    assert sum(u.is_management for u in p.uplinks) == 1


def test_profile_errors() -> None:
    with pytest.raises(ProfileError):
        parse_profile({"radios": [{"mac": "x"}]})
    with pytest.raises(ProfileError):
        parse_profile(
            {
                "radios": [
                    {
                        "mac": "02:00:00:00:00:01",
                        "phy": "p",
                        "model": "m",
                        "bands": [{"band": "2g", "channels": [{"range": "1", "flags": ["lol"]}]}],
                    }
                ]
            }
        )


def _state(n: int = 2) -> DesiredState:
    nets = tuple(DesiredBss(f"n{i}", f"S{i}", "wpa2", "password123", "eth1") for i in range(n))
    return DesiredState(
        radios=(DesiredRadio(RADIO_A, "wap0", True, "2g", 6, 20, None, nets),), country_code="DE"
    )


def test_client_simulation_is_deterministic_and_bounded() -> None:
    def run() -> list[tuple[str, int]]:
        clock = FakeClock()
        b = MockBackend(load_profile(MOCK_DIR / "default.yaml"), clock=clock)
        b.apply(_state())
        out = []
        for _ in range(50):
            clock.advance(30)
            st = b.stations()
            assert len({s.ifname for s in st}) <= 2
            per_if = {i: sum(1 for s in st if s.ifname == i) for i in ("wap0", "wap0_1")}
            assert all(0 <= c <= 5 for c in per_if.values())
            out.append((",".join(sorted(s.mac for s in st)), len(st)))
        return out

    assert run() == run()


def test_clients_disappear_when_ssid_removed() -> None:
    clock = FakeClock()
    b = MockBackend(load_profile(MOCK_DIR / "many-uplinks.yaml"), clock=clock)
    rid = b.profile.radios[0].id
    nets = tuple(DesiredBss(f"n{i}", f"S{i}", "wpa2", "password123", "eth1") for i in range(2))
    b.apply(DesiredState((DesiredRadio(rid, "wap0", True, "2g", 6, 20, None, nets),), "DE"))
    assert {s.ifname for s in b.stations()} == {"wap0", "wap0_1"}  # min 1 client per SSID in this profile
    b.apply(DesiredState((DesiredRadio(rid, "wap0", True, "2g", 6, 20, None, nets[:1]),), "DE"))
    assert {s.ifname for s in b.stations()} == {"wap0"}


def test_invalid_state_rejected_by_backend() -> None:
    b = MockBackend(load_profile(MOCK_DIR / "single-radio-limited.yaml"))
    rid = b.profile.radios[0].id
    nets = tuple(DesiredBss(f"n{i}", f"S{i}", "wpa2", "password123", "eth1") for i in range(2))
    with pytest.raises(ApplyError, match="at most 1"):
        b.apply(DesiredState((DesiredRadio(rid, "wap0", True, "2g", 6, 20, None, nets),), "DE"))


def test_fault_injection_and_rollback() -> None:
    b = MockBackend(load_profile(MOCK_DIR / "default.yaml"), clock=FakeClock())
    b.apply(_state(1))
    b.faults.fail_apply_count = 1
    with pytest.raises(ApplyError):
        b.apply(_state(2))
    assert {r.state for r in b.runtime() if r.radio_id == RADIO_A} == {"failed"}
    b.rollback()
    assert [x.ssid for r in b.runtime() for x in r.bss] == ["S0"]
    b.faults.down_uplinks = ["eth1"]
    assert not next(u for u in b.uplinks() if u.name == "eth1").up


def test_mock_never_spawns_processes(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a, **k):  # type: ignore[no-untyped-def]
        raise AssertionError("mock backend must not run commands")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    b = MockBackend(load_profile(MOCK_DIR / "default.yaml"))
    b.apply(_state())
    b.stations(), b.neighbors(), b.interfaces(), b.services(), b.system_info(), b.regulatory()
    b.rollback()
