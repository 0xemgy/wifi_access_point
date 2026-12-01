from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from wap import timeutil
from wap.backends.mock import MockBackend, load_profile
from wap.main import create_app
from wap.settings import Settings

REPO = Path(__file__).resolve().parents[2]
MOCK_DIR = REPO / "mock"
API = "/api/v1"
ADMIN_PASSWORD = "admin"
SECRET_PASSPHRASE = "Sup3r-Secret-WiFi!"


class FakeClock:
    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(autouse=True)
def _reset_clock() -> Iterator[None]:
    timeutil.reset()
    yield
    timeutil.reset()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def profile_name() -> str:
    return "default.yaml"


@pytest.fixture
def settings(tmp_path: Path, profile_name: str) -> Settings:
    return Settings(
        mode="mock",
        data_dir=tmp_path,
        mock_profile=MOCK_DIR / profile_name,
        argon2_time_cost=1,
        argon2_memory_kib=8,
        argon2_parallelism=1,
        cookie_secure=True,
        frontend_dist=tmp_path / "no-frontend",
    )


@pytest.fixture
def backend(settings: Settings, clock: FakeClock) -> MockBackend:
    return MockBackend(load_profile(settings.mock_profile), clock=clock)


@pytest.fixture
def app(settings: Settings, backend: MockBackend):  # type: ignore[no-untyped-def]
    application = create_app(settings, backend=backend)
    yield application
    application.state.ctx.db.dispose()


@pytest.fixture
def anon(app) -> TestClient:  # type: ignore[no-untyped-def]
    return TestClient(app, base_url="https://testserver")


def login(client: TestClient, username: str = "admin", password: str = ADMIN_PASSWORD) -> dict:
    r = client.post(f"{API}/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    client.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    return r.json()


@pytest.fixture
def client(anon: TestClient) -> TestClient:
    login(anon)
    return anon


RADIO_A = "02:00:00:aa:00:00"  # capable dual-band radio in default.yaml
RADIO_B = "02:00:00:bb:00:00"  # limited Intel-like radio


def create_network(client: TestClient, **overrides) -> dict:
    body = {
        "ssid": "Home",
        "passphrase": SECRET_PASSPHRASE,
        "security": "wpa2",
        "radio_id": RADIO_A,
        "uplink_id": "eth1",
        **overrides,
    }
    r = client.post(f"{API}/networks", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def apply(client: TestClient) -> dict:
    r = client.post(f"{API}/config/apply")
    assert r.status_code == 202, r.text
    state = client.get(f"{API}/config/state").json()
    assert state["phase"] == "idle"
    return state
