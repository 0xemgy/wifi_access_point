# User manual

The web interface manages the WiFi access point: which WiFi networks (SSIDs) are broadcast, which wired network each
of them belongs to, the radio settings, and the connected devices. Open `https://<container-ip>:8443/` and sign in.

## How changes work: save, review, apply

Changes are **not** active immediately. Every change (new network, changed password, other channel …) is first only
saved. A bar at the bottom of the page then shows the number of pending changes:

- **Review** lists every pending change.
- **Apply** checks the whole configuration against what the WiFi hardware can do, writes it and restarts the affected
  radios. WiFi devices on those radios are disconnected for a few seconds and reconnect by themselves.
- **Discard** throws the pending changes away and returns to the active configuration.

While applying, the bar shows *Configuration being validated* → *Configuration being applied*. If the WiFi does not come up with
the new configuration, the previous one is restored automatically: **Rollback performed**. The message explains why
(for example a channel the card refuses).

Changes that the hardware cannot do are rejected right away with an explanation, e.g. *"Radio 'X' supports at most
1 SSID(s)"* or *"Channel 13 does not allow access point operation"*. Warnings (yellow) do not block applying.

## Dashboard

Overview: WiFi status (*WiFi active*, *WiFi partially active*, *WiFi starting (radar check)*, *WiFi unavailable*, *WiFi off*), active networks,
connected clients, the radios and the last configuration change.

## WiFi Networks

One entry per SSID with its status, e.g. *Broadcasting*, *Disabled* or *Not applied yet*.

**Create a network:** *New network* →

| Field | Meaning |
|---|---|
| Network name (SSID) | the name devices see, up to 32 bytes |
| WiFi password | 8–63 characters; letters, digits and common symbols (no umlauts) |
| Security | *WPA2* (works with every device), *WPA2/WPA3* (mixed, recommended where offered), *WPA3* (newer devices only). WPA3 is only offered if the radio supports it. |
| Radio | which WiFi card/radio broadcasts it. All networks of one radio share its band and channel. |
| Network connection (bridge) | which wired network the WiFi devices land in (see below) |
| Hidden network | the name is not broadcast; devices must enter it manually (no real security gain) |
| Enabled | disabled networks keep their settings but are not broadcast |

The WiFi password can be changed at any time (*Change password*), but it is never shown again: write it down
somewhere safe. **Delete** removes a network for good.

**Network connections** (bottom of the page): the wired networks the container is connected to (`eth0`, `eth1`, …,
one per network the administrator gave the container in Proxmox). Give each one a clear name, e.g. "IoT (VLAN 20)",
because the container cannot know which Proxmox bridge it is attached to. The connection marked *management* is the
one through which you reach this web interface; bridging a WiFi network to it lets those WiFi devices reach the web
interface too (a warning is shown).

## Radios

One card per radio (a WiFi card can contain one or two radios). Settings apply to **all** networks of that radio:

| Setting | Notes |
|---|---|
| Radio enabled | switches all networks of this radio off/on |
| Frequency band | 2.4 GHz (range, compatibility) or 5 GHz (speed). A radio uses one band at a time. |
| Channel | *Automatic* only if the card supports automatic channel selection. 5 GHz channels 52–144 are **DFS** channels: the network appears only after a radar check of 1–10 minutes. |
| Channel width | 20 MHz is the most compatible; 40/80 MHz are faster but more prone to interference. Only widths possible on the chosen channel are offered. |
| Transmit power | *Automatic* (recommended) or a fixed value up to the legal limit of the channel |

*Limitations* lists what the hardware cannot do (e.g. "Only one SSID is supported on this radio"). Options the radio
does not support are not offered at all.

## Connected Clients

Devices currently connected, refreshed every 5 seconds: MAC address, network, signal, connection time and traffic.
Filter by network or radio. The IP address is usually only known for devices on the management network: the access
point does no routing and has no address in the other networks, so it cannot see their IP addresses (hover the
"unknown" label for this explanation).

## System

- **System information**: operating system, kernel, hostapd version, uptime; **WiFi hardware** with the regulatory
  domain (country) set on the Proxmox host.
- **Network interfaces** and **Services** (the helper and one hostapd per active radio).
- **Backup and restore**: *Download backup* saves the whole configuration including WiFi passwords, encrypted with a
  password you choose. *Restore configuration* loads such a file as pending changes; review and apply them.
- **Configuration history**: every applied configuration. *Restore* loads an older one as pending changes.
- **Audit log**: who changed what and when (passwords are never recorded).
- **Generated hostapd configuration**: preview of what will be written for each radio (passwords masked).

## Administration

Change your password, see where you are signed in and sign out other sessions. You are signed out automatically
after 30 minutes without activity. After 5 wrong passwords the login is locked for 15 minutes.

**Forgot the password?** See [install.md](install.md#first-login).

## Simulation mode

A banner *SIMULATION MODE* means the app runs with simulated hardware (development/demo). Nothing is
changed on the system there.
