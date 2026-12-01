# First deployment checklist

For the first installation on real hardware. Everything before this was tested with simulated hardware only, so
please note what happens at each step, including what works. The results go into the test report.

## Before you start

- [ ] Proxmox VE version: ______
- [ ] WiFi card (model / chipset): ______
- [ ] `bash host-check.sh > host-check.txt` run on the host ([proxmox.md](proxmox.md#1-check-the-host))
- [ ] Decided: container (recommended) or VM with PCIe passthrough
- [ ] Networks that should get an SSID, and their Proxmox bridges/VLANs: ______

## Host

- [ ] `iw` installed on the host
- [ ] Regulatory domain set (`iw reg get` shows your country)
- [ ] No host service uses the card

## Container and installation

- [ ] Container created (`create-container.sh` or by hand), all NICs with `firewall=0`
- [ ] Container started; `iw dev` **inside** the container shows the card
- [ ] `install.sh` finished without errors
- [ ] Web interface reachable at `https://<ip>:8443/`, login with the initial password, new password set

## WiFi

- [ ] *Radios* page shows the card with plausible capabilities (bands, number of SSIDs, limitations)
- [ ] One SSID on 2.4 GHz, applied: *WiFi active*; a phone connects and gets an IP address from the expected network
- [ ] Second SSID on another network (if the card supports several SSIDs): connects, lands in the other network
- [ ] 5 GHz (if supported): applied, phone connects
- [ ] WPA3 or WPA2/WPA3 (if offered): phone connects
- [ ] *Connected Clients* shows the phones
- [ ] An invalid change is rejected with an explanation; a working change can be applied again afterwards

## Restarts

- [ ] `rc-service wap-helper restart` (or `systemctl restart wap-helper`): WiFi comes back by itself
- [ ] Container stop, wait until the card is back on the host (`iw dev` on the host), start: WiFi comes back
- [ ] Reboot of the Proxmox host: container starts, WiFi comes back

## Send back

- [ ] `host-check.txt`, `/etc/pve/lxc/<vmid>.conf`
- [ ] `wap-admin diagnose` output and the logs ([troubleshooting.md](troubleshooting.md#what-to-send))
- [ ] This checklist with your notes, screenshots of anything unexpected
