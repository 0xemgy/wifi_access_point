# Proxmox host setup

This page covers everything on the **Proxmox VE host**: preparing the host, creating the container, and giving it
the networks and the WiFi card. Installing the application *inside* the container is described in
[install.md](install.md).

> Status: these steps have been tested with simulated hardware only (containers in CI with a simulated WiFi card).
> They have **not yet been verified on a real Proxmox host with a real WiFi card**. Please report what happens
> (see [What to send back](#what-to-send-back)).

## 1. Check the host

Copy `proxmox/host-check.sh` from the release bundle to the host and run it. It only reads information:

```sh
bash host-check.sh > host-check.txt
```

It shows the WiFi card and driver, whether the card supports access point mode, the regulatory domain and whether
a host program uses the card.

## 2. Prepare the host

1. **Install `iw`** (LXC needs it to move the WiFi card into the container): `apt install iw`
2. **No host program may use the card.** If NetworkManager, wpa_supplicant or iwd run on the host, make them ignore
   the WiFi interface (a stock Proxmox host runs none of them).
3. **Set the regulatory domain (country)** on the host. Unprivileged containers cannot change it, and the default "world" domain
   allows only a few channels with low power. (In a privileged container the application requests its configured
   country itself; Intel cards ignore the setting and determine the country by scanning.)

   ```sh
   echo "options cfg80211 ieee80211_regdom=DE" > /etc/modprobe.d/cfg80211.conf   # your country code
   iw reg set DE        # takes effect immediately; the file makes it permanent after a reboot
   iw reg get           # should show "country DE"
   ```

4. **Bridges for the networks.** Each network that should get its own SSID needs a Proxmox bridge (`vmbr1`, …) or a
   VLAN on a VLAN-aware bridge, exactly like for any other container. The access point does no routing, DHCP or
   firewalling: those stay with your router/firewall on that network.

## 3. Create the container

### Option A: script (recommended)

`proxmox/create-container.sh` creates an unprivileged Alpine container with the right settings, adds the WiFi card
and can install the application straight away. It shows everything and asks before making changes;
`--dry-run` only prints the commands.

```sh
bash create-container.sh --wifi wlp3s0 \
     --mgmt vmbr0 \
     --uplink vmbr1 --uplink vmbr0,tag=30 \
     --bundle /root/wap-0.1.0.tar.gz
```

| Option | Meaning |
|---|---|
| `--wifi wlp3s0` | the card's interface name on the host (`iw dev`) |
| `--mgmt vmbr0` | management network: the web interface is reachable here (DHCP, or `--ip 192.168.1.50/24 --gw 192.168.1.1`) |
| `--uplink vmbr1` | a network for SSIDs (no IP address in the container); repeat for more networks; `vmbr0,tag=30` = VLAN 30 |
| `--bundle FILE` | release bundle to install inside the container after it started |

### Option B: by hand

1. Create an unprivileged container from the Alpine template (GUI or `pct create`), 1 core, 512 MB RAM, 2 GB disk.
2. Network: `net0` (management) with an IP address; one more NIC per SSID network **without** an IP address
   (`ip=manual`). **Uncheck "Firewall"** on every NIC (or set `firewall=0`): the Proxmox firewall's MAC filter drops
   frames from WiFi clients.
3. Add the WiFi card. This is not possible in the GUI: add these lines to `/etc/pve/lxc/<vmid>.conf`
   (see `proxmox/lxc-wifi.conf.example`):

   ```
   lxc.net.10.type: phys
   lxc.net.10.link: wlp3s0
   lxc.net.10.name: wlp3s0
   lxc.net.10.flags: up
   ```

   Replace `wlp3s0` in **both** lines with the card's name on the host (`iw dev`). `name` must equal `link`: when the
   container stops, the card comes back to the host under the name it had in the container, and the next start
   looks for it under `link`. (Version 0.1.0 renamed the card to `wap0` inside the container, so it
   came back as `wap0`: see [troubleshooting](troubleshooting.md#the-container-does-not-start-after-a-stop).)

   While the container runs, the whole WiFi card belongs to it (`iw dev` on the host no longer shows it). When the
   container stops, the card returns to the host. This can take up to about two minutes: before starting the container
   again, check that `iw dev` on the host shows the card (see [troubleshooting](troubleshooting.md)).
4. Start the container and continue with [install.md](install.md).

### If the WiFi card does not appear in the container: hookscript

Some setups cannot move the card with the `lxc.net` lines. Then remove those lines and use the hookscript
`proxmox/wap-wifi-hook.sh`, which moves the card right after the container started:

```sh
cp wap-wifi-hook.sh /var/lib/vz/snippets/ && chmod +x /var/lib/vz/snippets/wap-wifi-hook.sh
echo "<vmid> $(cat /sys/class/ieee80211/phy0/macaddress)" >> /etc/wap-wifi-hook.conf   # phy of your card
pct set <vmid> --hookscript local:snippets/wap-wifi-hook.sh
```

The application waits for the card for up to two minutes after start and then restores the WiFi configuration.

## 4. Alternative: virtual machine with PCIe passthrough

If the container approach does not work reliably, the application runs unchanged in a small VM (Alpine or Debian)
with the WiFi card passed through (PCI passthrough requires IOMMU, see `host-check.sh`). Give the VM one network
device per network as above and install the application inside the VM with [install.md](install.md). In a VM the
regulatory domain can be set inside the VM.

## What to send back

After the first attempt, please send:

- `host-check.txt` (step 1)
- `/etc/pve/lxc/<vmid>.conf`
- from inside the container: `iw dev`, `ip -br link`, and the service logs (see [install.md](install.md#services-and-logs))
- what you saw in the web interface (screenshots are fine)

WiFi passphrases are never written to the logs.
