# WiFi Access Point Manager

Web application to manage a Linux multi-SSID WiFi access point (`hostapd`) running in a Proxmox LXC container.
Each SSID is bridged to a network connection provided by Proxmox. DHCP, DNS, routing and firewalling stay with the
existing network infrastructure.

**Status:** backend core (phase 2) and web interface (phase 3) implemented and tested against **simulated hardware
only**. Linux hardware backend and installer follow. Nothing has been verified on real WiFi hardware yet.

- Architecture: [docs/architecture.md](docs/architecture.md)
- Development (run in mock mode, tests): [docs/development.md](docs/development.md)
- Requirements: [spec.md](spec.md)
