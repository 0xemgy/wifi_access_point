"""Validation of a desired configuration against the reported hardware capabilities.

Stdlib only. Used by the web app (before saving/applying) and re-used by the privileged
helper as a second line of defence.
"""

from __future__ import annotations

import re
from collections import Counter

from .models import (
    BANDS,
    CHANNEL_WIDTHS,
    SECURITY_MODES,
    DesiredState,
    RadioCapabilities,
    UplinkInfo,
    ValidationResult,
    usable_channels,
)

IFNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,14}$")
COUNTRY_RE = re.compile(r"^[A-Z]{2}$")

# 5 GHz channel groups for wider channels (channel numbers of the 20 MHz sub-channels).
_5G_40 = [
    (36, 40),
    (44, 48),
    (52, 56),
    (60, 64),
    (100, 104),
    (108, 112),
    (116, 120),
    (124, 128),
    (132, 136),
    (140, 144),
    (149, 153),
    (157, 161),
    (165, 169),
]
_5G_80 = [
    (36, 40, 44, 48),
    (52, 56, 60, 64),
    (100, 104, 108, 112),
    (116, 120, 124, 128),
    (132, 136, 140, 144),
    (149, 153, 157, 161),
]


# --------------------------------------------------------------------------- field rules


def ssid_problem(ssid: str) -> str | None:
    """Return an error message if the SSID is not acceptable, else None."""
    if not isinstance(ssid, str) or ssid == "":
        return "SSID must not be empty."
    if len(ssid.encode("utf-8")) > 32:
        return "SSID must be at most 32 bytes (UTF-8)."
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in ssid):
        return "SSID must not contain control characters."
    return None


def passphrase_problem(passphrase: str) -> str | None:
    """WPA passphrase: 8-63 printable ASCII characters (IEEE 802.11i)."""
    if not isinstance(passphrase, str):
        return "Passphrase is required."
    if not 8 <= len(passphrase) <= 63:
        return "Passphrase must be 8 to 63 characters long."
    if any(not 0x20 <= ord(c) <= 0x7E for c in passphrase):
        return "Passphrase may only contain printable ASCII characters (no umlauts, no control characters)."
    return None


def ifname_problem(name: str) -> str | None:
    if not isinstance(name, str) or not IFNAME_RE.match(name):
        return "Invalid interface name."
    return None


def ht40_secondary(band: str, channel: int, usable: set[int]) -> int | None:
    """Return +1 (HT40+), -1 (HT40-) or None if 40 MHz is impossible on this channel."""
    if band == "2g":
        if channel + 4 in usable and channel <= 9:
            return 1
        if channel - 4 in usable and channel >= 5:
            return -1
        return None
    for pair in _5G_40:
        if channel in pair and all(c in usable for c in pair):
            return 1 if channel == pair[0] else -1
    return None


def vht80_block(channel: int) -> tuple[int, ...] | None:
    return next((b for b in _5G_80 if channel in b), None)


def vht80_center(channel: int) -> int | None:
    block = vht80_block(channel)
    return block[0] + 6 if block else None


# --------------------------------------------------------------------------- full validation


def validate_state(
    state: DesiredState,
    radios: list[RadioCapabilities],
    uplinks: list[UplinkInfo],
) -> ValidationResult:
    res = ValidationResult()
    caps = {r.id: r for r in radios}
    uplink_map = {u.name: u for u in uplinks}

    if state.country_code is not None and not COUNTRY_RE.match(state.country_code):
        res.error("country_invalid", "country_code", "Country code must be two upper-case letters.")

    ifnames: Counter[str] = Counter()
    any_active = False

    for radio in state.radios:
        rpath = f"radios/{radio.radio_id}"
        enabled_nets = list(radio.networks)  # the desired state only carries enabled networks
        cap = caps.get(radio.radio_id)

        if ifname_problem(radio.ifname) or (radio.base_ifname and ifname_problem(radio.base_ifname)):
            res.error("ifname_invalid", f"{rpath}/ifname", "Invalid interface name.")
        for name in radio.bss_ifnames():
            ifnames[name] += 1

        if cap is None:
            if radio.enabled and enabled_nets:
                res.error(
                    "radio_missing",
                    rpath,
                    "This radio is not present in the system; its networks cannot be activated.",
                )
            continue

        if not radio.enabled:
            if enabled_nets:
                res.warning(
                    "radio_disabled",
                    rpath,
                    f"Radio '{cap.model}' is disabled; its {len(enabled_nets)} enabled network(s) "
                    "will not be broadcast.",
                )
            continue

        if not enabled_nets:
            res.warning(
                "radio_no_networks",
                rpath,
                f"Radio '{cap.model}' is enabled but has no enabled network; it stays off.",
            )
            continue

        if not cap.ap_supported:
            res.error("ap_unsupported", rpath, f"Radio '{cap.model}' does not support access point mode.")
            continue

        any_active = True
        validate_radio_settings(res, rpath, radio.band, radio.channel, radio.width, radio.tx_power_dbm, cap)
        bcap = cap.band(radio.band)
        ch = bcap.channel(radio.channel) if bcap else None
        if ch is not None and ch.radar and cap.dfs_supported and state.country_code is None:
            res.error(
                "dfs_requires_country", f"{rpath}/channel", "DFS channels require a configured country code."
            )

        if len(enabled_nets) > cap.max_ap_interfaces:
            res.error(
                "too_many_ssids",
                rpath,
                f"Radio '{cap.model}' supports at most {cap.max_ap_interfaces} SSID(s), "
                f"but {len(enabled_nets)} are enabled.",
            )

        seen_ssids: Counter[str] = Counter(n.ssid for n in enabled_nets)
        for ssid, count in seen_ssids.items():
            if count > 1:
                res.error("duplicate_ssid", rpath, f"SSID '{ssid}' is used more than once on this radio.")

        for net in enabled_nets:
            npath = f"networks/{net.network_id}"
            if p := ssid_problem(net.ssid):
                res.error("ssid_invalid", f"{npath}/ssid", p)
            if net.security not in SECURITY_MODES:
                res.error("security_invalid", f"{npath}/security", "Unknown security mode.")
            elif net.security != "wpa2" and not cap.wpa3_supported:
                res.error(
                    "wpa3_unsupported",
                    f"{npath}/security",
                    f"Radio '{cap.model}' does not support WPA3; use WPA2.",
                )
            if p := passphrase_problem(net.passphrase):
                res.error("passphrase_invalid", f"{npath}/passphrase", p)
            uplink = uplink_map.get(net.uplink)
            if uplink is None:
                res.error(
                    "uplink_missing",
                    f"{npath}/uplink",
                    f"Network connection '{net.uplink}' is not available in the container.",
                )
            elif uplink.is_management:
                res.warning(
                    "uplink_management",
                    f"{npath}/uplink",
                    f"'{net.ssid}' is bridged to the management connection '{uplink.name}'. "
                    "WiFi clients on this network can reach the admin interface.",
                )
            elif not uplink.up:
                res.warning("uplink_down", f"{npath}/uplink", f"Network connection '{uplink.name}' is down.")

    for name, count in ifnames.items():
        if count > 1:
            res.error("ifname_duplicate", "radios", f"Interface name '{name}' is used more than once.")

    if not any_active and not res.errors:
        res.warning("nothing_active", "", "No network will be broadcast with this configuration.")
    return res


def validate_radio_settings(
    res: ValidationResult,
    rpath: str,
    band: str,
    channel: int,
    width: int,
    tx_power: int | None,
    cap: RadioCapabilities,
) -> None:
    if band not in BANDS:
        res.error("band_invalid", f"{rpath}/band", "Unknown frequency band.")
        return
    bcap = cap.band(band)
    if bcap is None:
        res.error("band_unsupported", f"{rpath}/band", f"Radio '{cap.model}' does not support this band.")
        return
    usable = usable_channels(cap, band)
    if not usable:
        res.error(
            "band_no_ap",
            f"{rpath}/band",
            f"AP mode is not permitted on any channel of this band for radio '{cap.model}'.",
        )
        return

    if width not in CHANNEL_WIDTHS or width not in bcap.widths:
        res.error(
            "width_unsupported", f"{rpath}/width", f"Channel width {width} MHz is not supported on this band."
        )

    usable_nums = {c.number for c in usable}
    if channel == 0:
        if not cap.acs_supported:
            res.error(
                "acs_unsupported",
                f"{rpath}/channel",
                "Automatic channel selection is not supported by this radio; choose a channel.",
            )
    else:
        ch = bcap.channel(channel)
        if ch is None or ch.disabled:
            res.error("channel_unavailable", f"{rpath}/channel", f"Channel {channel} is not available.")
            return
        if ch.radar:
            if not cap.dfs_supported:
                res.error(
                    "dfs_unsupported",
                    f"{rpath}/channel",
                    f"Channel {channel} requires radar detection (DFS), which this radio does not support.",
                )
                return
            res.warning(
                "dfs_channel",
                f"{rpath}/channel",
                f"Channel {channel} is a DFS channel: the network starts only after a radar check "
                "of 1 to 10 minutes and may move if radar is detected.",
            )
        elif ch.no_ir:
            res.error(
                "channel_no_ir",
                f"{rpath}/channel",
                f"Channel {channel} does not allow access point operation (regulatory 'no-IR').",
            )
            return
        if width == 40 and ht40_secondary(band, channel, usable_nums) is None:
            res.error("width_channel", f"{rpath}/width", f"40 MHz is not possible on channel {channel}.")
        if width == 80:
            block = vht80_block(channel) if band == "5g" else None
            if block is None or not all(c in usable_nums for c in block):
                res.error("width_channel", f"{rpath}/width", f"80 MHz is not possible on channel {channel}.")
        if tx_power is not None and tx_power > ch.max_power_dbm:
            res.error(
                "tx_power_range",
                f"{rpath}/tx_power_dbm",
                f"Maximum transmit power on channel {channel} is {ch.max_power_dbm:g} dBm.",
            )

    if tx_power is not None:
        if not cap.tx_power_settable:
            res.error(
                "tx_power_fixed", f"{rpath}/tx_power_dbm", "Transmit power cannot be changed on this radio."
            )
        elif not cap.tx_power_min_dbm <= tx_power <= cap.tx_power_max_dbm:
            res.error(
                "tx_power_range",
                f"{rpath}/tx_power_dbm",
                f"Transmit power must be between {cap.tx_power_min_dbm} and {cap.tx_power_max_dbm} dBm.",
            )
