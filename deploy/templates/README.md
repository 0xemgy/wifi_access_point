# Configuration templates (reference)

These files show what the configuration looks like. The application does **not** read them.

| File | What it shows |
|---|---|
| [hostapd-example.conf](hostapd-example.conf) | A hostapd configuration as `wap-helper` generates it for one radio with three SSIDs on three networks. Kept in sync with the code by a test. SSIDs are written hex-encoded (`ssid2=`) so that no character can change the meaning of the file. |
| [proxmox-host-interfaces.example](proxmox-host-interfaces.example) | Host bridges on the Proxmox host (`/etc/network/interfaces`), incl. a VLAN-aware bridge |
| [container-interfaces.example](container-interfaces.example) | Network configuration inside the container (normally written by Proxmox) |

The container settings on the Proxmox host are in [proxmox/lxc-wifi.conf.example](../../proxmox/lxc-wifi.conf.example).
