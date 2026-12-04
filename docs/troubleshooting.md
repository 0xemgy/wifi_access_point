# Troubleshooting

Start with the web interface (*Dashboard*, *System → Services*, the message of the last apply), then the logs.

| | Alpine (OpenRC) | Debian (systemd) |
|---|---|---|
| service status | `rc-service wap-helper status; rc-service wap-web status` | `systemctl status wap-helper wap-web` |
| logs | `grep wap- /var/log/messages \| tail -n 200` | `journalctl -u wap-helper -u wap-web -n 200` |
| diagnostics report | `su -s /bin/sh -c '/opt/wap/venv/bin/wap-admin diagnose' wap` | same |

hostapd's own messages appear in the `wap-helper` log (lines `hostapd[pid]: …`). WiFi passwords never appear in logs.

## The web interface is not reachable

- Are both services running? (table above)
- Correct address and port? `https://<management-ip>:8443/`. The installer prints the address; `ip -4 addr` in the
  container shows it. Note **https**.
- The browser warns about the certificate: expected with the self-signed certificate; confirm the exception.
- You are on a network without access: only the management network reaches the web interface (see
  [network.md](network.md)).

## "No WiFi radios were detected" / radio *Not found*

- In the container: `iw dev`. No interface → the card is not in the container.
- On the host: `iw dev` still shows the card → it was not moved. Check the `lxc.net.N.*` lines in
  `/etc/pve/lxc/<vmid>.conf` (link = the card's interface name on the host) or use the hookscript
  ([proxmox.md](proxmox.md)).
- **Container restarted quickly after a stop:** when a container stops, the kernel returns the WiFi card to the host,
  but this can take a while (in our tests up to ~2 minutes with a Debian/systemd container, immediate with Alpine).
  If the container starts again before the card is back, it starts without the card. Stop the container, wait until
  `iw dev` on the host shows the card again, then start it. With the hookscript method the application waits up to
  2 minutes for the card after start.
- `iw list` on the host shows no `AP` in *Supported interface modes* → the card/driver cannot be an access point
  ([hardware.md](hardware.md)).

## The container does not start after a stop

Proxmox reports that the network device (`lxc.net.10.link`) does not exist. When the container stops, the WiFi card
returns to the host under the name it had **in the container**. If that differs from `link`, the next start fails.

- On the host, `iw dev` shows the card's current name. If it is `wap0` (renamed by v0.1.0) or the old `name` from the
  container config, rename it back: `ip link set <current name> name <link name>`. A host reboot also restores the
  original name.
- Make `lxc.net.10.name` equal to `lxc.net.10.link` in `/etc/pve/lxc/<vmid>.conf` ([proxmox.md](proxmox.md)).
- No card at all in `iw dev`: it has not returned yet; see "Container restarted quickly" above.

## Applying fails / "Rollback performed"

The message under the apply bar contains the reason, often with the last hostapd lines. Common causes:

| Message contains | Meaning / fix |
|---|---|
| `firmware did not determine a regulatory domain` | Intel cards learn the country from other WiFi networks. The card received none that announces it: check the antennas, or place it within range of another network |
| `Failed to set country code` / note *"the regulatory domain of the Proxmox host is used"* | The container may not change the regulatory domain. The application retries without it automatically; set the country on the host ([proxmox.md](proxmox.md#2-prepare-the-host)). DFS channels need it, so choose a non-DFS channel or fix the host setting. |
| `did not become ready within 30 s` | hostapd hangs in a start phase; look at the hostapd lines in the helper log. With automatic channel selection try a fixed channel. |
| `hostapd exited with code 1` and the hostapd lines mention the channel or frequency | The channel is probably not allowed for AP mode under the current regulatory domain or by the driver; choose another channel. |
| `Network bridge setup failed` | An `ip` command failed; the helper log shows which. In unprivileged containers this can indicate missing permissions (risk R3). |
| `The WiFi helper is not running` | Start `wap-helper` (table above) and check its log. |

## Devices cannot connect, or connect but get no IP address

- Wrong password: re-enter it on the device. For WPA3 networks the device must support WPA3; use *WPA2/WPA3* for
  mixed environments.
- Connected but no IP address: the WiFi network is bridged to a wired network whose DHCP server is not reachable.
  Check that the container NIC is on the right bridge/VLAN and that **firewall=0** is set on that NIC (Proxmox MAC
  filter). Check the DHCP server of that network.
- The device appears under *Connected Clients* but has no traffic: same as above (bridge/VLAN/firewall).

## Only 2.4 GHz / few channels available

- The regulatory domain is "world" (`00`): set the country on the host (`iw reg get`, [proxmox.md](proxmox.md)).
- The card does not allow AP mode on 5 GHz (typical for Intel cards): see [hardware.md](hardware.md).

## The network takes minutes to appear after applying (5 GHz)

DFS channels (52–144) require a radar check of 1–10 minutes before transmitting (*Radar check* in the interface).
Choose a channel from 36–48 or 149–165 (where allowed) to avoid this.

## Forgot the admin password

```sh
su -s /bin/sh -c '/opt/wap/venv/bin/wap-admin reset-password' wap
```

prints a new random password (change it at the next login). Too many failed logins lock the account for 15 minutes.

## Start from scratch

Remove all WiFi networks in the web interface and apply, or reinstall: `sh /opt/wap/uninstall.sh --purge` and run
`install.sh` again (configuration and passwords are lost; export a backup first).

## What to send

When asking for help, send:

1. `wap-admin diagnose` output (command above): JSON with hardware, network and application state, **without**
   passwords, WiFi passphrases or client addresses. Have a look before sending it.
2. The logs (table above), last 300 lines.
3. From the container: `iw list`, `iw dev`, `ip -br link`. From the host: `host-check.sh` output.
