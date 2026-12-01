# WiFi Access Point Manager

Web application to manage a Linux multi-SSID WiFi access point (`hostapd`) running in a Proxmox LXC container.
Each SSID is bridged to a network connection provided by Proxmox. DHCP, DNS, routing and firewalling stay with the
existing network infrastructure.

**Status:** backend core (phase 2), web interface (phase 3) and the Linux WiFi backend with its privileged helper
(phase 4) are implemented. They are tested against **simulated hardware**: mock profiles on any OS, and in CI against
kernel-simulated radios (`mac80211_hwsim`) with real hostapd and a real WiFi client. The installer (phase 5) is
tested in Alpine and Debian containers with a simulated WiFi card.
**Nothing has been verified on real WiFi hardware or in a Proxmox container yet.**

- Proxmox host setup: [docs/proxmox.md](docs/proxmox.md)
- Installation in the container: [docs/install.md](docs/install.md)
- Architecture: [docs/architecture.md](docs/architecture.md)
- Development (run in mock mode, tests): [docs/development.md](docs/development.md)
- Requirements: [spec.md](spec.md)
