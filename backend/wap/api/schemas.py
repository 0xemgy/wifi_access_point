"""Request/response models. Passphrases are write-only: no response model contains them."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from wap.core.validate import IFNAME_RE, passphrase_problem, ssid_problem

SecurityMode = Literal["wpa2", "wpa2_wpa3", "wpa3"]
BandName = Literal["2g", "5g"]  # configurable
CapBandName = Literal["2g", "5g", "6g"]  # reported by a radio (6 GHz: display only)
MAC_PATTERN = r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _check_ssid(v: str) -> str:
    if p := ssid_problem(v):
        raise ValueError(p)
    return v


def _check_passphrase(v: str) -> str:
    if p := passphrase_problem(v):
        raise ValueError(p)
    return v


# --------------------------------------------------------------------------- auth


class LoginRequest(StrictModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class PasswordChangeRequest(StrictModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class SessionInfo(BaseModel):
    username: str
    csrf_token: str
    must_change_password: bool
    expires_at: datetime
    idle_timeout_minutes: int
    mode: str


class SessionListItem(BaseModel):
    id: str
    created_at: datetime
    last_seen_at: datetime
    client_ip: str
    user_agent: str
    current: bool


# --------------------------------------------------------------------------- networks


class NetworkCreate(StrictModel):
    ssid: str
    passphrase: str
    security: SecurityMode = "wpa2"
    radio_id: str = Field(pattern=MAC_PATTERN)
    uplink_id: str = Field(min_length=1, max_length=15)
    enabled: bool = True
    hidden: bool = False

    @field_validator("ssid")
    @classmethod
    def validate_ssid(cls, v: str) -> str:
        return _check_ssid(v)

    @field_validator("passphrase")
    @classmethod
    def validate_passphrase(cls, v: str) -> str:
        return _check_passphrase(v)


class NetworkUpdate(StrictModel):
    ssid: str | None = None
    security: SecurityMode | None = None
    radio_id: str | None = Field(default=None, pattern=MAC_PATTERN)
    uplink_id: str | None = Field(default=None, min_length=1, max_length=15)
    enabled: bool | None = None
    hidden: bool | None = None

    @field_validator("ssid")
    @classmethod
    def validate_ssid(cls, v: str | None) -> str | None:
        return None if v is None else _check_ssid(v)


class PassphraseUpdate(StrictModel):
    passphrase: str

    @field_validator("passphrase")
    @classmethod
    def validate_passphrase(cls, v: str) -> str:
        return _check_passphrase(v)


class NetworkOut(BaseModel):
    id: str
    ssid: str
    enabled: bool
    security: SecurityMode
    hidden: bool
    radio_id: str
    uplink_id: str
    position: int
    passphrase_set: bool = True
    created_at: datetime
    updated_at: datetime
    status: str = "not_applied"  # active | inactive | not_applied
    client_count: int = 0


# --------------------------------------------------------------------------- radios


class RadioUpdate(StrictModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    enabled: bool | None = None
    band: BandName | None = None
    channel: int | None = Field(default=None, ge=0, le=196)
    width: Literal[20, 40, 80] | None = None
    tx_power_dbm: int | None = Field(default=None, ge=-10, le=40)


class ChannelOut(BaseModel):
    number: int
    freq_mhz: int
    max_power_dbm: float
    usable: bool
    dfs: bool
    reason: str = ""
    widths: list[int]


class BandOut(BaseModel):
    band: CapBandName
    widths: list[int]
    standards: list[str]
    usable_channel_count: int


class CapabilitiesOut(BaseModel):
    phy: str
    model: str
    driver: str
    ap_supported: bool
    max_ap_interfaces: int
    bands: list[BandOut]
    acs_supported: bool
    dfs_supported: bool
    wpa3_supported: bool
    tx_power_settable: bool
    tx_power_min_dbm: int
    tx_power_max_dbm: int


class RuntimeOut(BaseModel):
    state: str
    channel: int | None = None
    message: str = ""


class RadioOut(BaseModel):
    id: str
    name: str
    position: int
    ifname: str
    enabled: bool
    band: BandName
    channel: int
    width: int
    tx_power_dbm: int | None
    present: bool
    capabilities: CapabilitiesOut | None
    limitations: list[str]
    runtime: RuntimeOut
    network_count: int
    enabled_network_count: int


# --------------------------------------------------------------------------- uplinks


class UplinkUpdate(StrictModel):
    label: str = Field(min_length=1, max_length=64)


class UplinkOut(BaseModel):
    id: str
    label: str
    present: bool
    up: bool
    mac: str
    addresses: list[str]
    is_management: bool
    bridge: str
    network_count: int


# --------------------------------------------------------------------------- config / backup / misc


class ExportRequest(StrictModel):
    password: str = Field(min_length=8, max_length=256)


class FaultsUpdate(StrictModel):
    fail_apply_count: int | None = Field(default=None, ge=0, le=100)
    fail_rollback: bool | None = None
    missing_radios: list[str] | None = None
    down_uplinks: list[str] | None = None

    @field_validator("down_uplinks")
    @classmethod
    def validate_names(cls, v: list[str] | None) -> list[str] | None:
        if v and any(not IFNAME_RE.match(x) for x in v):
            raise ValueError("invalid interface name")
        return v


class Message(BaseModel):
    message: str
    data: dict[str, Any] | None = None
