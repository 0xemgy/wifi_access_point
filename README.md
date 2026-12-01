# WiFi Access Point Manager

Web application to manage a Linux multi-SSID WiFi access point (`hostapd`) running in a Proxmox LXC container.
Each SSID is bridged to a network connection provided by Proxmox. DHCP, DNS, routing and firewalling stay with the
existing network infrastructure.

**Status:** architecture phase. See [docs/architecture.md](docs/architecture.md) and the requirements in [spec.md](spec.md).
