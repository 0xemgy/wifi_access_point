# Installation in the container

This page covers installing, upgrading and removing the application **inside** the container (or VM). Preparing the
Proxmox host and creating the container: [proxmox.md](proxmox.md). (`proxmox/create-container.sh` can run these
steps for you.)

Supported: **Alpine Linux** 3.21+ (OpenRC, recommended) and **Debian 13** (systemd), x86_64.

> Status: installation, services, restarts and upgrades are tested automatically in Alpine and Debian containers
> with a simulated WiFi card. Not yet verified with a real WiFi card in a Proxmox container.

## Install

1. Download the release bundle `wap-<version>.tar.gz` (GitHub releases) and copy it into the container, e.g. from
   the Proxmox host: `pct push <vmid> wap-0.1.0.tar.gz /root/wap-0.1.0.tar.gz`
2. Inside the container (`pct enter <vmid>`), as root:

   ```sh
   cd /root
   tar -xzf wap-0.1.0.tar.gz
   sh wap-0.1.0/deploy/install.sh
   ```

The installer:

- installs `hostapd`, `iw`, `iproute2`, `python3`, `openssl` with the distribution's package manager (the Python
  packages come from the bundle, no compiler or internet access needed for them),
- disables the distribution's own hostapd service (the application starts hostapd itself),
- creates the system user `wap`, the directories `/opt/wap` (program), `/etc/wap` (configuration, TLS certificate)
  and `/var/lib/wap` (database, encryption key),
- creates a self-signed TLS certificate and the admin account with a random password,
- installs and starts the services `wap-helper` (root, controls the WiFi) and `wap-web` (web interface, user `wap`).

Options (`install.sh --help`): `--port` (default 8443), `--listen` (default `::`, all IPv4 and IPv6 addresses), `--country` (default `DE`),
`--no-start`.

## First login

Open `https://<container-ip>:8443/`. The browser warns about the self-signed certificate; confirm it once.
User `admin`, password in `/root/wap-initial-password`:

```sh
cat /root/wap-initial-password
```

You must choose a new password at the first login. Delete the file afterwards.

**Forgot the password?** Inside the container:

```sh
su -s /bin/sh -c '/opt/wap/venv/bin/wap-admin reset-password' wap
```

## Where the web interface can be reached

Only the management network (`eth0`) has an IP address in the container; the other networks are connected
without an address. The web interface is therefore only reachable from the management network, even though it listens
on all addresses. If an SSID is bridged to the management network, its WiFi clients can reach the web interface
too (the interface warns about this).

## Configuration

`/etc/wap/wap.toml` (written at the first installation, kept on upgrades). Restart `wap-web` after changes.

| Setting | Default | Meaning |
|---|---|---|
| `port`, `host` | `8443`, `::` | web interface address. `::` = all IPv4 and IPv6 addresses; without IPv6 in the container it falls back to IPv4 only. Installations of v0.1.0 have `0.0.0.0` (IPv4 only): change it to `"::"` for IPv6 access |
| `tls_cert`, `tls_key` | `/etc/wap/tls/*.pem` | replace with your own certificate if you like (key readable by group `wap`) |
| `country_code` | `DE` | country written into the hostapd configuration (the host's regulatory domain still applies) |
| `session_idle_minutes` | `30` | automatic logout |

## Services and logs

| | Alpine (OpenRC) | Debian (systemd) |
|---|---|---|
| status | `rc-service wap-web status` | `systemctl status wap-web` |
| restart | `rc-service wap-web restart` | `systemctl restart wap-web` |
| logs | `grep wap- /var/log/messages` | `journalctl -u wap-helper -u wap-web` |

Diagnostics report for troubleshooting (no secrets): `su -s /bin/sh -c '/opt/wap/venv/bin/wap-admin diagnose' wap`.
See [troubleshooting.md](troubleshooting.md).

`wap-helper` runs as root and controls hostapd, interfaces and bridges; `wap-web` runs as user `wap` and has no
privileges. Stopping `wap-helper` switches the WiFi off.

## Upgrade

Run `install.sh` from the new bundle. Configuration, database, passwords and WiFi settings are kept; the services
restart, and the WiFi comes back with the last applied configuration. Before larger upgrades, export a backup in the
web interface (System → Backup and restore), or take a Proxmox backup of the container.

## Uninstall

```sh
sh /opt/wap/uninstall.sh            # removes program and services, keeps /etc/wap and /var/lib/wap
sh /opt/wap/uninstall.sh --purge    # also deletes configuration, database, secrets and the user "wap"
```

Distribution packages (hostapd, iw, python3, …) are not removed.

## Backups

- In the web interface: System → Backup and restore exports the configuration including WiFi passphrases, encrypted
  with a password you choose.
- The configuration history (last 50 applied revisions) lives in the database.
- The whole container: Proxmox backup (`vzdump`).
