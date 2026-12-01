# Network architecture

The container is a pure **access point**: it connects WiFi devices to existing wired networks at layer 2. Routing,
DHCP, DNS and firewalling stay with the existing router/firewall of each network.

```mermaid
flowchart LR
  subgraph HOST[Proxmox host]
    vmbr0[vmbr0: LAN + management]
    vmbr1[vmbr1: IoT]
    CARD[(WiFi card)]
    subgraph CT[Container]
      eth0 --- br0[br-eth0]
      eth1 --- br1[br-eth1]
      br0 --- W0[wap0: SSID Home]
      br1 --- W1[wap0_1: SSID IoT]
      WEB[web interface on the management address]
    end
    vmbr0 -. veth .- eth0
    vmbr1 -. veth .- eth1
    CARD == moved into the container ==> W0
  end
  R[(Router / firewall / DHCP)] --- vmbr0
  R --- vmbr1
  Phone((Phone)) -. WiFi Home .- W0
  Sensor((Sensor)) -. WiFi IoT .- W1
```

A phone on SSID *Home* gets its IP address from the DHCP server of the LAN, exactly as if it were plugged into a LAN
socket. A sensor on SSID *IoT* lands in the IoT network. The access point does not see or change this traffic.

## Who does what

| Proxmox host (administrator, once) | Container (the application, at runtime) |
|---|---|
| Host bridges `vmbr*` / VLANs for each network | Detects the container's network connections `eth*` |
| One container NIC per network, **firewall off** | Creates a bridge `br-<eth>` for each connection that has an SSID |
| Moves the WiFi card into the container (`lxc.net.N.type: phys`, or hookscript) | Detects the card's capabilities, creates the WiFi interfaces (`wap0`, `wap0_1`, …) |
| Regulatory domain (country) of the WiFi card | Writes hostapd configurations, starts/supervises one hostapd per radio |
| Installs `iw` on the host | Validates every change against the card's limits, applies with automatic rollback |
| Backups of the container (vzdump) | Configuration backups and history in the web interface |

The application never changes the Proxmox host configuration.

## Details

- **One NIC per network.** The container cannot see host bridges. Each network that should get an SSID is a
  separate container NIC (`net1`, `net2`, …), attached to a host bridge or to a VLAN of a VLAN-aware bridge (`tag=`).
  Inside the container they are plain `ethN` interfaces. Give them labels in the web interface.
- **No addresses except management.** Only the management NIC (`eth0`) has an IP address. The other NICs are
  connected without an address, so devices in those networks cannot reach the web interface.
- **Bridges in the container.** For each NIC with at least one SSID the helper creates `br-ethN` with `ethN` and the
  WiFi interfaces as ports. Several SSIDs (also from different radios) can share one network. If an SSID is put on
  the management network, the helper moves the management address from `eth0` to `br-eth0` (same MAC address) and
  back when the SSID is removed. The web interface stays reachable at the same address.
- **Firewall off on the container NICs.** The Proxmox firewall's MAC filter only lets the container's own MAC
  addresses through; frames from WiFi devices would be dropped. Filter traffic on your router/firewall instead.
- **Client IP addresses** are only visible for devices on the management network, because the access point has no
  address (and no ARP table) in the other networks. This is intended.
- **WiFi interface names.** Radio *n* (in the order the radios were detected) uses `wap<n>` for its first SSID and
  `wap<n>_1`, `wap<n>_2`, … for further SSIDs.

Configuration examples: [deploy/templates/](../deploy/templates/) and
[proxmox/lxc-wifi.conf.example](../proxmox/lxc-wifi.conf.example).
