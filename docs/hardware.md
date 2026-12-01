# WiFi hardware requirements

The WiFi card decides what the access point can do: how many SSIDs, which bands, whether WPA3 and automatic channel
selection work. The application reads these capabilities from the card and only offers what it supports.

> Note: none of the cards below has been tested with this application yet. The recommendations reflect how the
> Linux drivers generally behave in access point mode. Check your card with `proxmox/host-check.sh`.

## Requirements

- A **Linux driver with access point (AP) mode via nl80211**: `iw list` must list `AP` under
  *Supported interface modes*. Most in-kernel drivers based on mac80211 qualify.
- For **several SSIDs on one radio**: *valid interface combinations* in `iw list` must allow more than one AP, e.g.
  `#{ AP, mesh point } <= 8`. With `#{ AP } <= 1` only one SSID per radio is possible.
- For **5 GHz**: the 5 GHz channels must not all be marked `no IR` in `iw list` under the host's regulatory domain.
- **2.4 and 5 GHz at the same time** needs two radios: two cards, or one card that shows up as two `phy` devices
  (e.g. some MediaTek MT7915 boards). A single radio uses one band at a time.
- The card must be used **exclusively** by the container while it runs (it is moved into the container).

## Recommendations

| Chipset family (driver) | Typical result | Comment |
|---|---|---|
| MediaTek MT7915 / MT7916 / MT7986 (`mt7915e`) | very good | 802.11ax, several SSIDs per radio, DFS, WPA3. Common on PCIe/M.2 cards made for routers. |
| MediaTek MT7612E / MT7610E (`mt76x2e`, `mt76x0e`) | good | 802.11ac, several SSIDs |
| Qualcomm Atheros AR9xxx (`ath9k`) | good | 802.11n only, but very mature AP support with several SSIDs |
| Qualcomm Atheros QCA988x/QCA99x0 (`ath10k`) | good (firmware-dependent) | 802.11ac; AP and multi-SSID depend on the firmware variant |
| MediaTek MT7921 / MT7922 (`mt7921e`) | limited | AP mode in recent kernels, usually only one SSID; mainly a client card |
| Intel AX200 / AX210 / BE200 (`iwlwifi`) | **not recommended** | Only one SSID; 5 GHz AP mode is normally blocked by the card's own regulatory logic (`no IR`), leaving 2.4 GHz only |
| Realtek (various) | **not recommended** | AP support in the in-kernel drivers (`rtw88`, `rtw89`) is limited; out-of-tree drivers often do not support nl80211 AP mode properly |
| Broadcom (`brcmfmac`) | limited | AP mode with firmware restrictions, usually one SSID |

USB adapters with a suitable chipset (e.g. MediaTek MT7612U) also work in principle; the whole USB device is moved
into the container the same way. For a permanent installation an internal PCIe/M.2 card is more robust.

## What the application detects and shows

On the *Radios* page each radio lists its **limitations**, for example "Only one SSID (AP interface) is supported on
this radio", "AP mode is not permitted on any 5 GHz channel", "WPA3 is not supported", "Automatic channel selection
is not supported". Settings that are not possible are not offered.

How the capabilities are detected (from `iw list`, details in [architecture §3](architecture.md#linux-implementation-phase-4)):

| Capability | Source |
|---|---|
| AP mode, number of SSIDs | supported interface modes, valid interface combinations (capped at 16) |
| Bands, channels, power limits | frequency list incl. `disabled`, `no IR`, `radar detection` flags |
| 40/80 MHz | HT40 / VHT capabilities |
| DFS (radar) channels | `radar detect widths` in the interface combinations |
| WPA3 | BIP-CMAC cipher + authentication frames handled by hostapd |
| Automatic channel selection | channel busy times in `iw dev <if> survey dump` |

These rules are heuristics that cover common drivers. If something is detected wrongly on your card, please send the
output of `wap-admin diagnose` and `iw list` (see [troubleshooting.md](troubleshooting.md#what-to-send)).
